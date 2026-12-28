const MCP_TOOL = /\bmcp__([A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*?)__([A-Za-z0-9_-]+)/g;
const MCP_HOST_PREFIX = /^(?:claude_ai_|claude_code_|plugin_)/;

/* A tool name as a person reads it: the service, then what it does. Shared by the session page's technical
   details and the reason it gives for being listed. */
export function humanTool(text: string): string {
  return text.replace(MCP_TOOL, (whole, server: string, tool: string) => {
    const service = server.replace(MCP_HOST_PREFIX, '').replace(/_+/g, ' ').trim();
    const action = tool.replace(/_+/g, ' ').trim();
    if (!action) return whole;
    return (service ? `${service} · ` : '') + action;
  });
}
