// The burndown replay's panel projection for the paseo-plugins Compass panel, named by that
// profile's replay_panel. replay.py puts the plugin folder in place of __PLUGIN__, bundles it with
// the plugin's esbuild, and runs it on each captured /api/paseo/session answer. The port and
// binding are placeholders the projection needs and never dials.
import { readFileSync } from "node:fs";
import { panel, keepReview } from "__PLUGIN__/shared/compass";
import { project } from "__PLUGIN__/client/project";
const file = process.argv[2];
const body = JSON.parse(readFileSync(file, "utf8"));
const r = panel.safeParse(body);
if (!r.success) { console.log(JSON.stringify({ refusal: "update-compass", issues: r.error.issues.slice(0, 5) })); process.exit(0); }
const data: any = r.data;
if (!keepReview(data)) delete data.keep_goal;
const reason = data.session.annotation_reading_withheld_reason;
const stopped = reason?.startsWith("cancelled") ? "cancelled" : "failed";
const snap: any = { state: "panel", panel: data, port: 4811, binding: "x",
  ...(!data.reading_job && reason && data.drift_view.latest_check_withheld === true && { stopped }) };
const out: any = project(snap, { workspaceId: "w", agentId: "a" }, "title");
const s = out.session;
console.log(JSON.stringify(s ? { check: s.check, step: s.step, lines: s.lines, blocked: s.blocked, unsettled: s.unsettled, keep: s.keep && { sentence: s.keep.sentence ?? s.keep } , goalSource: s.goal?.source } : out, null, 1));
