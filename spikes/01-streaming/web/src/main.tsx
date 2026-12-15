import { createRoot } from "react-dom/client";
import { AgentInterface, agUIAdapter, fetchLLM } from "@openuidev/react-ui";
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";
import "@openuidev/react-ui/styles/index.css";

// AG-UI on the wire: Pydantic AI's AGUIAdapter on the server, OpenUI's agUIAdapter here.
// Messages are already AG-UI shaped, so the default identity message format applies.
const llm = fetchLLM({ url: "/api/chat", streamAdapter: agUIAdapter() });

createRoot(document.getElementById("root")!).render(
  <AgentInterface
    llm={llm}
    componentLibrary={openuiChatLibrary}
    agentName="KubeScryer (spike 1)"
    theme={{ mode: "light" }}
    starters={[
      { displayText: "Unhealthy deployments in shop", prompt: "Which deployments in shop have fewer available replicas than desired?" },
      { displayText: "Slow namespace", prompt: "List deployments in the namespace called slow." },
      { displayText: "Forbidden namespace", prompt: "List deployments in the namespace called broken." },
    ]}
  />,
);
