import { openGateway } from "../gateway.js";
import { startMcpHttp, startStdioMcp } from "../mcp.js";
import { HttpRelayClient } from "../relayHttp.js";
import { parseArgs } from "./args.js";

const args = parseArgs(process.argv.slice(2));
const owner = typeof args.owner === "string" ? args.owner : "";
const relayUrl = typeof args.relay === "string" ? args.relay : "";
if (!owner || !relayUrl) {
  console.error("usage: mcp --owner <id> --relay <url> [--bot <name>] [--http <port>] [--state <file>]");
  process.exit(1);
}

const gateway = await openGateway({
  ownerId: owner,
  botName: typeof args.bot === "string" ? args.bot : `${owner}-bot`,
  relay: new HttpRelayClient(relayUrl),
  statePath: typeof args.state === "string" ? `${args.state.replace(/\/$/, "")}/gateway.json` : undefined,
});

console.error(JSON.stringify({ botBridge: "gateway", identity: gateway.exportIdentity() }));

if (args.http === undefined) {
  startStdioMcp(gateway);
} else {
  const port = Number(args.http);
  if (!Number.isInteger(port) || port < 0) {
    console.error("invalid --http port");
    process.exit(1);
  }
  const http = await startMcpHttp(gateway, port);
  console.error(JSON.stringify({ botBridge: "mcp", url: http.url }));
}
