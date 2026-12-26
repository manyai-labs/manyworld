import { lazy } from "react";

export const CityInformationPanel = lazy(() =>
  import("../workspaces/CityInformationPanel").then((mod) => ({ default: mod.CityInformationPanel })),
);
export const CommonsWorkspace = lazy(() =>
  import("../workspaces/CommonsWorkspace").then((mod) => ({ default: mod.CommonsWorkspace })),
);
export const PeopleWorkspace = lazy(() =>
  import("../workspaces/PeopleWorkspace").then((mod) => ({ default: mod.PeopleWorkspace })),
);
export const WorldWorkspace = lazy(() =>
  import("../workspaces/WorldWorkspace").then((mod) => ({ default: mod.WorldWorkspace })),
);
export const OrganizationsWorkspace = lazy(() =>
  import("../workspaces/OrganizationsWorkspace").then((mod) => ({ default: mod.OrganizationsWorkspace })),
);
export const MarketsWorkspace = lazy(() =>
  import("../workspaces/MarketsWorkspace").then((mod) => ({ default: mod.MarketsWorkspace })),
);
export const PoliticsLawWorkspace = lazy(() =>
  import("../workspaces/PoliticsLawWorkspace").then((mod) => ({ default: mod.PoliticsLawWorkspace })),
);
export const ExperimentsWorkspace = lazy(() =>
  import("../workspaces/ExperimentsWorkspace").then((mod) => ({ default: mod.ExperimentsWorkspace })),
);
export const CounterfactualStudioWorkspace = lazy(() =>
  import("../workspaces/CounterfactualStudioWorkspace").then((mod) => ({ default: mod.CounterfactualStudioWorkspace })),
);
export const CityOperationsWorkspace = lazy(() =>
  import("../workspaces/CityOperationsWorkspace").then((mod) => ({ default: mod.CityOperationsWorkspace })),
);
export const MultiverseDiffWorkspace = lazy(() =>
  import("../workspaces/MultiverseDiffWorkspace").then((mod) => ({ default: mod.MultiverseDiffWorkspace })),
);
export const SeasonBroadcastView = lazy(() =>
  import("../workspaces/SeasonBroadcastView").then((mod) => ({ default: mod.SeasonBroadcastView })),
);
export const LivingCivilizationWorkspace = lazy(() =>
  import("../workspaces/LivingCivilizationWorkspace").then((mod) => ({ default: mod.LivingCivilizationWorkspace })),
);
