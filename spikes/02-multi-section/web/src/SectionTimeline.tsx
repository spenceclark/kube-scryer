import { Renderer } from "@openuidev/react-lang";
import { TimelineEntry, type ToolCallTimelineComponent } from "@openuidev/react-ui";
import { openuiChatLibrary } from "@openuidev/react-ui/genui-lib";

/**
 * Replaces AgentInterface's turn timeline so that every text segment written between tool
 * calls renders as its own visual section, in stream order, instead of being folded into the
 * collapsed "Behind the scenes" list as "thought" prose. The last segment of a finished turn
 * is still rendered by AgentInterface itself as the answer, below this component.
 */
export const SectionTimeline: ToolCallTimelineComponent = ({ steps, isLast }) => (
  <div className="ks-sections">
    {steps.map((step) =>
      step.type === "text" ? (
        <section key={`text-${step.id}`} className="ks-section" data-section-id={step.id}>
          <Renderer response={step.text} library={openuiChatLibrary} isStreaming={false} />
        </section>
      ) : (
        <TimelineEntry key={step.activity.id} activity={step.activity} isLast={isLast} />
      ),
    )}
  </div>
);
