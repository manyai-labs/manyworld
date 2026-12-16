import { useQuery } from "@tanstack/react-query";
import { Navigate, useLocation } from "react-router";
import { workspaceApi } from "./api";

export function LocalCityHome({ destination = "world" }: { destination?: string }) {
  const location = useLocation();
  const query = useQuery({
    queryKey: ["local-city-home"],
    queryFn: ({ signal }) => workspaceApi<{ run_id: string }>("/api/run/status", { signal }),
    retry: false,
  });
  const search = new URLSearchParams(location.search);
  if (destination === "world" && !search.has("population")) search.set("population", "all");
  if (query.data?.run_id) {
    return <Navigate to={"/runs/" + encodeURIComponent(query.data.run_id) + "/" + destination + "?" + search + location.hash} replace />;
  }
  return <main className="city-boot cw-boot-page">
    <section className="cw-card cw-boot-card">
      <p className="eyebrow">Manyworld · Civic Weather Room</p>
      <h1>Manyworld · City</h1>
      {query.isPending ? (
        <p role="status" className="mt-3 text-sm text-[var(--ae-text-2)]">
          Identifying the current run…
        </p>
      ) : (
        <div className="mt-4 flex flex-col items-start gap-3">
          <p role="alert" className="world-os-error w-full mb-0">
            The current run could not be identified. {query.error?.message}
          </p>
          <button type="button" className="cw-btn cw-btn--primary" onClick={() => query.refetch()}>
            Retry
          </button>
        </div>
      )}
    </section>
  </main>;
}
