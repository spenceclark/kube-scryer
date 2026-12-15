import { createRoot } from "react-dom/client";
import { AgentInterface, agUIAdapter, fetchLLM, restStorage } from "@openuidev/react-ui";
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";
import "@openuidev/react-ui/styles/index.css";
import { SectionTimeline } from "./SectionTimeline";
import "./styles.css";

// ?mode=synthetic&variant=ok|fail|crash|truncated replays a scripted stream; default is the model.
const params = new URLSearchParams(window.location.search);
const forwarded = new URLSearchParams(params);
forwarded.delete("timeline");
const query = forwarded.toString();
const llm = fetchLLM({ url: `/api/chat${query ? `?${query}` : ""}`, streamAdapter: agUIAdapter() });
// ?timeline=stock shows AgentInterface's default rendering for comparison.
const components = params.get("timeline") === "stock" ? undefined : { ToolCallTimeline: SectionTimeline };
// Finished turns are saved by the backend and read back here, so reopening a thread
// replays the stored answer without calling the model.
const storage = restStorage({ baseUrl: "/api/threads" });

const QUESTION =
  "Show unhealthy deployments, compare CPU requests across namespaces and identify services with no ready endpoints.";

createRoot(document.getElementById("root")!).render(
  <AgentInterface
    llm={llm}
    storage={storage}
    components={components}
    componentLibrary={openuiChatLibrary}
    agentName={`KubeScryer spike 2 (${params.get("mode") ?? "model"} ${params.get("variant") ?? ""})`}
    theme={{ mode: "light" }}
    starters={[{ displayText: "Three-part health check", prompt: QUESTION }]}
  />,
);
