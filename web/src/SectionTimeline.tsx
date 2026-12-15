import { Renderer } from "@openuidev/react-lang";
import { TimelineEntry, type ToolCallTimelineComponent } from "@openuidev/react-ui";
import { library } from "./library";

/**
 * Renders every text segment written between tool calls as its own visual section, in order.
 * The stock timeline folds all but the last segment into "Behind the scenes". The last segment is
 * still rendered by AgentInterface, below this component.
 */
export const SectionTimeline: ToolCallTimelineComponent = ({ steps, isLast }) => (
  <div className="ks-sections">
    {steps.map((step) =>
      step.type === "text" ? (
        <section key={`text-${step.id}`}>
          <Renderer response={step.text} library={library} isStreaming={false} />
        </section>
      ) : (
        <TimelineEntry key={step.activity.id} activity={step.activity} isLast={isLast} />
      ),
    )}
  </div>
);
