import type { TicketRunStage } from "../api/tickets";
import { ms, runStageLabels, stageWidth } from "../lib/runTrace";

export function TraceStages({ stages, total }: { stages: TicketRunStage[]; total: number }) {
  return <ol>
    {stages.map((stage, index) => {
      const title = runStageLabels[stage.name] ?? "其他阶段";
      const notes = [
        stage.ok === false ? "失败" : "",
        stage.hits !== undefined ? stage.hits + " 条命中" : "",
        stage.used === true ? "已使用" : stage.used === false ? "未使用" : ""
      ].filter(Boolean);
      return <li key={`${stage.name}-${index}`}>
        <span>{title}{notes.map(note => " · " + note).join("")}</span>
        <i aria-hidden="true"><b style={{ width: stageWidth(stage.duration_ms, total) }} /></i>
        <span>{ms(stage.duration_ms)}</span>
      </li>;
    })}
  </ol>;
}
