// REM's guard for opencode: asks rem_guard.py before every tool call. A no, or a guard that doesn't answer, stops the call.
import { spawn } from "node:child_process"
import { fileURLToPath } from "node:url"

const GUARD = fileURLToPath(new URL("../rem_guard.py", import.meta.url))

function judge(event) {
  return new Promise((ok, no) => {
    const p = spawn("python3", [GUARD, "hook"], { stdio: ["pipe", "pipe", "pipe"], timeout: 300000 }); let out = "", err = ""
    p.stdout.on("data", d => (out += d)); p.stderr.on("data", d => (err += d)); p.stdin.on("error", () => {}); p.on("error", no); p.stdin.end(JSON.stringify(event))
    p.on("close", code => { if (code !== 0) return no(new Error(`REM: the guard stopped working, so this can't run. ${err.trim().slice(-300)}`)); try { ok(out.trim() ? JSON.parse(out) : null) } catch { no(new Error("REM: the guard gave no clear answer, so this can't run.")) } })
  })
}
/** What the person typed last in this session, or nothing. */
async function typed(ctx, sessionID) {
  try {
    const got = await ctx.session.context({ sessionID }), list = Array.isArray(got) ? got : got?.data ?? got?.messages ?? [], m = list.filter(m => (m.type ?? m.role ?? m.info?.role) === "user").at(-1)
    return m?.text ?? (m?.parts ?? m?.content ?? []).map?.(p => p.text ?? "").join(" ") ?? ""
  } catch { return "" }
}

export default {
  id: "rem.guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", async event => {
      const said = await judge({ agent: "opencode", session_id: event.sessionID, tool_use_id: event.callID ?? event.id, cwd: ctx.location.directory, tool_name: event.tool, tool_input: event.input, lastUserInput: await typed(ctx, event.sessionID) })
      if (said && said.decision !== "allow") throw new Error(said.reason)
    })
  },
}
