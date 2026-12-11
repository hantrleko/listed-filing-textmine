import { defineRailway, project, service } from "railway/iac";
// This repository manages only its own resources in the environment. Other
// repositories export their own partial name.
// See https://docs.railway.com/infrastructure-as-code#multi-repo-projects
export const partial = "listed-filing-textmine";
export default defineRailway(() => {
  const listedFilingTextmine = service("listed-filing-textmine", {
    // builder from CaC: "NIXPACKS"
    start: "streamlit run app/dashboard.py --server.port ${PORT:-8501} --server.address 0.0.0.0 --server.headless true --server.fileWatcherType none",
    replicas: { "sfo": 1 },
  });

  return project("listed-filing-textmine", {
    variables: { managed: false },
    resources: [listedFilingTextmine],
  });
});
