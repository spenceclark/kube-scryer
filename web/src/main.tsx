import "@fontsource-variable/inter";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/sora/600.css";
import { AgentInterface, agUIAdapter, fetchLLM, restStorage } from "@openuidev/react-ui";
import "@openuidev/react-ui/styles/index.css";
import { createRoot } from "react-dom/client";
import logo from "../../assets/logo-mark.png";
import "../../design/tokens.css";
import { Answer } from "./Answer";
import { ConsentDialog } from "./consent";
import { Inspector } from "./Inspector";
import { library } from "./library";
import { MetaProvider, useMeta } from "./meta";
import { scopedFetch } from "./scope";
import { SectionTimeline } from "./SectionTimeline";
import { SETTINGS, SettingsPage } from "./Settings";
import { Sidebar } from "./Sidebar";
import "./styles.css";
import "./k8s/k8s.css";
import { theme } from "./theme";
import { Provenance, ScopeControl, ThreadActions } from "./ThreadBar";

const llm = fetchLLM({ url: "/api/chat", streamAdapter: agUIAdapter(), fetch: scopedFetch });
const storage = restStorage({ baseUrl: "/api/threads", fetch: scopedFetch });
const components = { AssistantMessage: Answer, ToolCallTimeline: SectionTimeline };

const STARTERS = [
  "Which deployments have fewer available replicas than requested, and why?",
  "Compare CPU and memory requests, limits and usage by workload.",
  "Which services have no ready endpoints?",
  "Which pods have restarted most, and what is causing it?",
].map((prompt) => ({ displayText: prompt, prompt }));

const SETUP = `uv run kubescryer identity create --kubeconfig PATH --context NAME
uv run kubescryer clusters add NAME-kubescryer.kubeconfig`;

const setup = (
  <AgentInterface.Welcome>
    <div className="ks-setup">
      <img src={logo} alt="" />
      <h1>Connect a cluster</h1>
      <p>
        KubeScryer never reads <code>~/.kube/config</code> by itself. Create a read-only identity
        for it, register the kubeconfig that writes, then reload this page:
      </p>
      <pre>{SETUP}</pre>
    </div>
  </AgentInterface.Welcome>
);

const welcome = (
  <AgentInterface.Welcome
    title="What do you want to see?"
    description="Ask about the selected cluster. Read-only: nothing is ever changed."
    image={<img className="ks-welcome-mark" src={logo} alt="" />}
    starters={STARTERS}
    starterVariant="long"
  />
);

function App() {
  const { meta } = useMeta();
  return (
    <AgentInterface
      llm={llm}
      storage={storage}
      components={components}
      componentLibrary={library}
      agentName="KubeScryer"
      logoUrl={logo}
      theme={theme}
    >
      <AgentInterface.Sidebar>
        <Sidebar />
      </AgentInterface.Sidebar>
      <AgentInterface.ThreadHeader
        start={<ScopeControl />}
        center={<Provenance />}
        end={
          <>
            <Inspector />
            <ThreadActions />
          </>
        }
        showChatActions={false}
      />
      <AgentInterface.Route path={SETTINGS}>
        <SettingsPage />
      </AgentInterface.Route>
      {/* Slots are found by element type, so Welcome cannot be wrapped in a component. */}
      {meta?.contexts.length === 0 ? setup : welcome}
    </AgentInterface>
  );
}

// The SDK starts with the sidebar closed until the user opens it once; history should be visible.
const SIDEBAR_KEY = "openui-agent-sidebar-open";
if (localStorage.getItem(SIDEBAR_KEY) === null) localStorage.setItem(SIDEBAR_KEY, "true");

createRoot(document.getElementById("root")!).render(
  <MetaProvider>
    <App />
    <ConsentDialog />
  </MetaProvider>,
);
