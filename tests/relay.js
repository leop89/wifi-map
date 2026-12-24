// A small private message relay for test_page.py. A line on stdin is a command:
//   pub <topic> <base64>   send a message        mute   silently stop delivering to everyone now connected
const { Aedes } = require('aedes'), http = require('http'), ws = require('ws');
(async () => {
  const relay = await Aedes.createBroker(), muted = new Set();
  relay.authorizeForward = (client, packet) => muted.has(client.id) ? null : packet;
  const plain = require('net').createServer(relay.handle).listen(0, '127.0.0.1', () => {
    server.listen(0, '127.0.0.1', () => console.log(server.address().port, plain.address().port)); });
  const server = http.createServer();
  new ws.WebSocketServer({ server, handleProtocols: () => 'mqtt' }).on('connection', (c, req) => relay.handle(ws.createWebSocketStream(c), req));
  require('readline').createInterface({ input: process.stdin }).on('line', line => {
    if (line === 'mute') for (const id in relay.clients) muted.add(id);
    else if (line.startsWith('pub ')) { const [, topic, data = ''] = line.split(' '); relay.publish({ topic, payload: Buffer.from(data, 'base64'), qos: 0 }, () => {}); }
  }).on('close', () => process.exit());
})();
