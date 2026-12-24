// A small private message relay for test_page.py. A line on stdin is a command:
//   pub <json>   send a live-walk message        mute   silently stop delivering to everyone now connected
const { Aedes } = require('aedes'), http = require('http'), ws = require('ws');
const TOPIC = 'leop89-wifi-map/7c1e94d2ab60/walk';
(async () => {
  const relay = await Aedes.createBroker(), muted = new Set();
  relay.authorizeForward = (client, packet) => muted.has(client.id) ? null : packet;
  const server = http.createServer().listen(0, '127.0.0.1', () => console.log(server.address().port));
  new ws.WebSocketServer({ server, handleProtocols: () => 'mqtt' }).on('connection', (c, req) => relay.handle(ws.createWebSocketStream(c), req));
  require('readline').createInterface({ input: process.stdin }).on('line', line => {
    if (line === 'mute') for (const id in relay.clients) muted.add(id);
    else if (line.startsWith('pub ')) relay.publish({ topic: TOPIC, payload: Buffer.from(line.slice(4)), qos: 0 }, () => {});
  }).on('close', () => process.exit());
})();
