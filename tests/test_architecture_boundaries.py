import ast
from collections.abc import Iterator
from importlib import import_module
from inspect import Parameter, signature
import os
from pathlib import Path
from typing import get_type_hints


RETAINED_SYMBOLS = {
    "hosted.auth": (
        "AuthFailure",
        "LoginThrottlePolicy",
        "SessionCredentials",
        "UserRecord",
    ),
    "engine.types": (
        "ActionEnvelope",
        "Clause",
        "ValidationError",
    ),
    "agents.passports": (
        "LocalCitizenshipService",
        "SqlitePassportRepository",
    ),
}

REMOVED_SYMBOLS = {
    "hosted.auth": (
        "AuthService",
        "AuthStore",
        "InviteRecord",
        "PendingUser",
        "SessionRecord",
        "AuthenticatedSession",
        "login_throttle_key",
    ),
    "engine.types": (
        "Money",
        "Contract",
        "Obligation",
        "LegalMatter",
        "LegalDecision",
        "Claim",
        "InformationExposure",
        "Bill",
        "PolicyRuleChange",
        "Region",
        "FxOrder",
        "DatasetManifest",
        "ScenarioPack",
    ),
    "agents.passports": ("PassportRepository",),
}


def test_retained_architecture_symbols_remain_importable():
    for module_name, symbol_names in RETAINED_SYMBOLS.items():
        module = import_module(module_name)
        missing = [name for name in symbol_names if not hasattr(module, name)]
        assert not missing, f"{module_name} no longer exposes {missing}"


def test_removed_architecture_symbols_do_not_return():
    for module_name, symbol_names in REMOVED_SYMBOLS.items():
        module = import_module(module_name)
        restored = [name for name in symbol_names if hasattr(module, name)]
        assert not restored, f"{module_name} restored retired symbols {restored}"


def test_prepared_attach_uses_an_optional_concrete_passport_repository():
    passports = import_module("agents.passports")
    constructor = passports.LocalCitizenshipService.__init__
    repository = signature(constructor).parameters["repository"]
    # Prepared-run attachment reuses validated storage without initializing it.
    # This concrete seam must not restore the retired PassportRepository protocol.
    assert repository.kind is Parameter.KEYWORD_ONLY
    assert repository.default is None
    assert get_type_hints(constructor)["repository"] == passports.SqlitePassportRepository | None


def test_backend_package_layering_is_strictly_acyclic():
    """Enforce strict downward-only imports: engine <- agents <- world <- server <- hosted."""
    repo_root = Path(__file__).resolve().parents[1]
    layer_rank = {
        "engine": 0,
        "agents": 1,
        "world": 2,
        "server": 3,
        "hosted": 4,
    }
    violations: list[str] = []
    for pkg, src_rank in layer_rank.items():
        for path in sorted((repo_root / pkg).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            rel = path.relative_to(repo_root).as_posix()
            for node in ast.walk(tree):
                targets: list[str] = []
                if isinstance(node, ast.Import):
                    targets = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    targets = [node.module]
                for target in targets:
                    dst_pkg = target.split(".", 1)[0]
                    if dst_pkg in layer_rank and layer_rank[dst_pkg] > src_rank:
                        violations.append(f"{rel}:{node.lineno} imports {target}")
    assert not violations, (
        "Upward or cyclic backend package imports detected:\n" + "\n".join(violations)
    )


def _iter_package_python_files(repo_root: Path, pkg: str) -> Iterator[Path]:
    pkg_root = repo_root / pkg
    if not pkg_root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(pkg_root):
        dirnames.sort()
        if pkg == "reports" and Path(dirpath) == pkg_root and "out" in dirnames:
            dirnames.remove("out")
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                yield Path(dirpath) / filename


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _resolve_relative_import(cur_mod: str, is_pkg: bool, level: int, module: str | None) -> str:
    pkg_parts = cur_mod.split(".") if is_pkg else cur_mod.split(".")[:-1]
    ascend = level - 1
    if ascend > len(pkg_parts) or (ascend == len(pkg_parts) and not module):
        return ""
    base_parts = pkg_parts[: len(pkg_parts) - ascend] if ascend > 0 else pkg_parts
    if not base_parts:
        return ""
    if module:
        return ".".join(base_parts + module.split("."))
    return ".".join(base_parts)


def _record_import_edges(
    node: ast.AST,
    *,
    mod: str,
    is_pkg: bool,
    known_modules: set[str],
    edges: set[str],
) -> None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            for candidate in (alias.name, alias.name.rsplit(".", 1)[0]):
                if candidate in known_modules and candidate != mod:
                    edges.add(candidate)
                    break
    elif isinstance(node, ast.ImportFrom):
        base_mod = (
            _resolve_relative_import(mod, is_pkg, node.level, node.module)
            if node.level > 0
            else (node.module or "")
        )
        if not base_mod:
            return
        candidates = [base_mod] + [
            f"{base_mod}.{alias.name}"
            for alias in node.names
            if alias.name != "*"
        ]
        for candidate in candidates:
            if candidate in known_modules and candidate != mod:
                edges.add(candidate)


def _collect_module_imports(
    tree: ast.Module,
    *,
    mod: str,
    is_pkg: bool,
    known_modules: set[str],
    top_only: bool,
) -> set[str]:
    edges: set[str] = set()
    stack: list[ast.AST] = list(reversed(tree.body))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.If):
            if _is_type_checking_guard(node.test):
                # Skip typing-only `if TYPE_CHECKING:` body, but keep runtime `else:` branch.
                stack.extend(reversed(node.orelse))
                continue
            stack.extend(reversed(node.orelse))
            stack.extend(reversed(node.body))
            continue
        if top_only and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            _record_import_edges(
                node,
                mod=mod,
                is_pkg=is_pkg,
                known_modules=known_modules,
                edges=edges,
            )
            continue
        if top_only:
            # Descend into module-level runtime blocks (`try`, `with`, `for`, `while`, `match`, `class`).
            for child in reversed(list(ast.iter_child_nodes(node))):
                if isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)):
                    stack.append(child)
        else:
            stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return edges


def _tarjan_cycles(nodes: list[str], graph: dict[str, set[str]]) -> set[frozenset[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycles: set[frozenset[str]] = set()

    def strongconnect(vertex: str) -> None:
        nonlocal index
        indices[vertex] = lowlink[vertex] = index
        index += 1
        stack.append(vertex)
        on_stack.add(vertex)
        for neighbor in sorted(graph.get(vertex, ())):
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[vertex] = min(lowlink[vertex], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[vertex] = min(lowlink[vertex], indices[neighbor])
        if lowlink[vertex] == indices[vertex]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == vertex:
                    break
            if len(component) > 1:
                cycles.add(frozenset(component))

    for node in sorted(nodes):
        if node not in indices:
            strongconnect(node)
    return cycles


def test_import_graph_helpers_handle_relative_bounds_and_type_checking_else():
    assert _resolve_relative_import("engine.core", False, 1, "store") == "engine.store"
    assert _resolve_relative_import("engine.core", False, 2, "agents.foo") == ""
    assert _resolve_relative_import("engine.packs", True, 1, "registry") == "engine.packs.registry"

    sample = ast.parse(
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    import engine.store\n"
        "else:\n"
        "    import engine.ledger\n"
        "try:\n"
        "    import engine.types\n"
        "except ImportError:\n"
        "    import engine.schema\n"
        "def deferred():\n"
        "    import engine.core\n"
    )
    known = {"engine.core", "engine.ledger", "engine.schema", "engine.store", "engine.types"}
    top_edges = _collect_module_imports(
        sample, mod="engine.other", is_pkg=False, known_modules=known, top_only=True
    )
    assert top_edges == {"engine.ledger", "engine.types", "engine.schema"}
    full_edges = _collect_module_imports(
        sample, mod="engine.other", is_pkg=False, known_modules=known, top_only=False
    )
    assert full_edges == {"engine.ledger", "engine.types", "engine.schema", "engine.core"}


def test_backend_and_research_never_import_cli_run():
    """CLI ``run.py`` must never be imported by backend, domain, or research packages."""
    repo_root = Path(__file__).resolve().parents[1]
    protected_packages = (
        "engine",
        "agents",
        "world",
        "server",
        "hosted",
        "llm",
        "research",
        "reports",
        "arena",
        "oracle",
        "experiments",
        "communications",
        "city",
        "causal",
    )
    violations: list[str] = []
    for pkg in protected_packages:
        for path in _iter_package_python_files(repo_root, pkg):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            rel = path.relative_to(repo_root).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "run" or alias.name.startswith("run."):
                            violations.append(f"{rel}:{node.lineno} imports {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    if node.module == "run" or node.module.startswith("run."):
                        violations.append(f"{rel}:{node.lineno} imports from {node.module}")
    assert not violations, (
        "Non-CLI packages must import world.bootstrap instead of CLI run.py:\n"
        + "\n".join(violations)
    )


def test_backend_module_import_cycles_do_not_grow():
    """Ratchet: backend import cycles are pinned to known legacy SCCs; prune when eliminated."""
    repo_root = Path(__file__).resolve().parents[1]
    core_packages = ("engine", "agents", "world", "server", "hosted", "llm")
    mod_to_file: dict[str, Path] = {}
    for pkg in core_packages:
        for path in _iter_package_python_files(repo_root, pkg):
            parts = list(path.relative_to(repo_root).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mod_to_file[".".join(parts)] = path

    known_modules = set(mod_to_file)
    top_level_graph: dict[str, set[str]] = {}
    full_graph: dict[str, set[str]] = {}
    for mod, path in mod_to_file.items():
        is_pkg = path.name == "__init__.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        top_level_graph[mod] = _collect_module_imports(
            tree, mod=mod, is_pkg=is_pkg, known_modules=known_modules, top_only=True
        )
        full_graph[mod] = _collect_module_imports(
            tree, mod=mod, is_pkg=is_pkg, known_modules=known_modules, top_only=False
        )

    # Known legacy SCCs at P1C baseline; update/prune immediately when P2 removes a cycle.
    allowed_top_level_cycles = {
        frozenset({"engine.migrations", "engine.migrations.registry"}),
    }
    allowed_full_cycles = {
        frozenset({
            "agents.decision_candidates",
            "agents.domain_candidates",
            "agents.domain_options",
        }),
        frozenset({"agents.domain_observations", "agents.prompts"}),
        frozenset({"engine.actions", "engine.core", "engine.packs", "engine.packs.registry"}),
        frozenset({"engine.migrations", "engine.migrations.registry"}),
        frozenset({"llm.adapters", "llm.openrouter_decisions", "llm.typesafe_decisions"}),
    }

    actual_top_level = _tarjan_cycles(list(mod_to_file), top_level_graph)
    assert actual_top_level == allowed_top_level_cycles, (
        "Top-level backend import cycles changed.\n"
        f"Unexpected: {sorted(sorted(c) for c in (actual_top_level - allowed_top_level_cycles))}\n"
        f"Resolved (prune from allowlist): {sorted(sorted(c) for c in (allowed_top_level_cycles - actual_top_level))}"
    )

    actual_full = _tarjan_cycles(list(mod_to_file), full_graph)
    assert actual_full == allowed_full_cycles, (
        "Backend module import cycles changed.\n"
        f"Unexpected: {sorted(sorted(c) for c in (actual_full - allowed_full_cycles))}\n"
        f"Resolved (prune from allowlist): {sorted(sorted(c) for c in (allowed_full_cycles - actual_full))}"
    )


def test_zero_dead_semantics_21_runtime_branches():
    """Dead ``>= 21`` runtime checks must never return in backend packages."""
    repo_root = Path(__file__).resolve().parents[1]
    violations: list[str] = []
    for pkg in ("engine", "agents", "world", "server", "hosted", "llm"):
        for path in sorted((repo_root / pkg).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            rel = path.relative_to(repo_root).as_posix()
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Compare)
                    and len(node.ops) == 1
                    and isinstance(node.ops[0], ast.GtE)
                    and len(node.comparators) == 1
                    and isinstance(node.comparators[0], ast.Constant)
                    and node.comparators[0].value == 21
                ):
                    violations.append(f"{rel}:{node.lineno} contains dead >= 21 guard")
    assert not violations, (
        "Dead >= 21 semantics guards detected:\n" + "\n".join(violations)
    )


def test_kernel_v2_decomposed_modules_are_importable():
    expected = {
        "engine.packs": ("DomainPack", "BaseDomainPack", "PackRegistry", "EstatesPack"),
        "engine.legacy_replay": ("LEGACY_SEMANTICS_BOUNDARY", "resolve_legacy_semantics_version"),
        "engine.semantics": ("is_kernel_v2", "require_semantics_version"),
        "world.bootstrap": ("open_run", "fork_run", "replay_headless"),
        "agents.prompt_slices": ("SYSTEM_PREFIX", "assemble_domain_system_prompt"),
        "llm.budget": ("Governor", "BudgetReservation", "PriorityProviderGate"),
        "llm.router": ("LLMRequest", "LLMResponse", "RoutePlan", "RouteTarget"),
        "llm.transport": ("ProviderUnavailable", "finalize_provider_failure"),
        "llm.replay_store": ("lookup_recorded_call", "compute_replay_execution_stats"),
    }
    for mod_name, symbols in expected.items():
        mod = import_module(mod_name)
        missing = [s for s in symbols if not hasattr(mod, s)]
        assert not missing, f"{mod_name} missing {missing}"
