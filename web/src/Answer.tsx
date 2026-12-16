import { useThread, useThreadList } from "@openuidev/react-headless";
import {
  BuiltinActionType,
  buildMessage,
  parseMessage,
  Renderer,
  type ActionEvent,
} from "@openuidev/react-lang";
import type { AssistantMessageComponent } from "@openuidev/react-ui";
import type { Run } from "./api";
import { sections } from "./dropped";
import { library } from "./library";
import { useMeta } from "./meta";
import { programs } from "./programs";
import { dollars, summary, total } from "./totals";

/** The last section of an answer, with what the whole answer took below it. */
export const Answer: AssistantMessageComponent = ({ message, isStreaming }) => {
  const processMessage = useThread((s) => s.processMessage);
  const streaming = isStreaming ?? false;
  const { content } = parseMessage(message.content ?? "", { streaming });
  const parts = streaming ? programs(content ?? "") : sections(content ?? "");

  // Clicking a follow-up asks it. The library has no forms or custom actions.
  const act = (event: ActionEvent) => {
    if (event.type !== BuiltinActionType.ContinueConversation) return;
    const text = event.humanFriendlyMessage;
    const context = [`User clicked: ${text}`];
    void processMessage({ role: "user", content: buildMessage({ content: text, context }) });
  };
  // The stock component is not exported, so its wrapper is repeated here for its layout.
  return (
    <div className="openui-shell-thread-message-assistant openui-shell-thread-message-assistant--without-logo">
      <div className="openui-shell-thread-message-assistant__content">
        {parts.length > 0 && (
          <div className="ks-sections">
            {parts.map((program, i) => (
              <Renderer
                key={i}
                response={program}
                library={library}
                isStreaming={streaming && i === parts.length - 1}
                onAction={act}
              />
            ))}
          </div>
        )}
        {!streaming && <Totals answerId={message.id} />}
      </div>
    </div>
  );
};

const count = (n: number) => n.toLocaleString("en");

function details(run: Run): string {
  const u = run.usage;
  if (!u) return `${run.model}\nNo token counts were reported before this ended`;
  return [
    run.model,
    `${count(u.requests)} model requests`,
    `${count(u.input_tokens)} input tokens, ${count(u.cache_read_tokens)} of them from cache`,
    `${count(u.output_tokens)} output tokens`,
    u.cost_usd == null ? "Cost not known" : `About ${dollars(u.cost_usd)} at list prices`,
  ].join("\n");
}

function Totals({ answerId }: { answerId: string }) {
  const { meta } = useMeta();
  const threadId = useThreadList((s) => s.selectedThreadId);
  const messages = useThread((s) => s.messages);
  const at = messages.findIndex((m) => m.id === answerId);
  const question = messages.slice(0, at).filter((m) => m.role === "user").at(-1);
  const all = threadId ? meta?.threads[threadId]?.runs : undefined;
  const runs = (all ?? []).filter((r) => r.finished_at);
  const run = question && runs.find((r) => r.question_id === question.id);
  if (!run) return null;

  const chat = runs.length > 1 && run === runs.at(-1) ? total(runs) : null;
  const missing = chat?.unmeasured ? `, ${chat.unmeasured} without token counts` : "";
  return (
    <div className="ks-totals">
      <span title={details(run)}>{summary(total([run]))}</span>
      {chat && (
        <span>
          Whole chat ({runs.length} answers{missing}): {summary(chat)}
        </span>
      )}
    </div>
  );
}
