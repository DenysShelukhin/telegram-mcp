/* Pure local host simulation: no network, Telegram, credentials or Drive writes. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { webcrypto, createHash } = require('node:crypto');
const { File } = require('node:buffer');
const html = fs.readFileSync('src/telegram_mcp/file_card.html', 'utf8');
assert.ok(html.includes("Telegram Files · v6"));
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const spec = JSON.parse(fs.readFileSync('tests/synthetic_pdf_spec.json', 'utf8'));
let fixture = Buffer.from(spec.header, 'ascii');
const offsets = {};
spec.objects.forEach((body, index) => {
  offsets['offset_'+index] = String(fixture.length).padStart(10, '0');
  fixture = Buffer.concat([fixture, Buffer.from((index+1)+' 0 obj\n'+body+'\nendobj\n', 'ascii')]);
});
offsets.xref = fixture.length;
const trailer = spec.trailer.replace(/\{(offset_\d+|xref)\}/g, (_, key) => offsets[key]);
const fixtureBytes = Buffer.concat([fixture, Buffer.from(trailer, 'ascii')]);
async function scenario(options = {}) {
  // Synthetic opaque OGG bytes exercise transport, not audio decoding.
  const bytes = options.audio ? Buffer.concat([Buffer.from('OggS'), Buffer.alloc(300000)]) : fixtureBytes;
  const sha = createHash('sha256').update(bytes).digest('hex');
  const artifact = { account:'test', file_handle:'local-test',
    file_name:options.audio?'synthetic.ogg':'transport-probe.pdf',
    mime_type:options.audio?'audio/ogg':'application/pdf', size_bytes:bytes.length, sha256:sha };
  const calls = [];
  const elements = Object.fromEntries(['status', 'export', 'name', 'download'].map(id => [id, {hidden: true, disabled: true}]));
  const host = {
    toolOutput: artifact,
    async callTool(name, args) {
      calls.push(name);
      if(options.refreshGlobals)listeners["openai:set_globals"]();
      assert.equal(args.account, 'test');
      assert.equal(args.file_handle, 'local-test');
      if (name === 'telegram_file_bytes') return {_meta: {fileChunk: {offset: args.offset,
        sha256: options.wrongHash ? 'wrong' : sha, base64: bytes.subarray(args.offset,args.offset+256*1024).toString('base64')}}};
      assert.equal(name, 'telegram_publish_file');
      assert.equal(args.file.file_id, 'opaque-test');
      if(options.serverReject)return {isError:true,content:[{type:'text',text:
        'native_file_download_rejected_or_failed; reason=probe_url_rejected; transport_shape={"scheme":"https","hostname":"unapproved.example"} https://unapproved.example/private?token=secret'}]};
      return {structuredContent: {status: options.publishFails ? 'failure' : 'native_export_verified'}};
    },
    async uploadFile(file) {
      calls.push('uploadFile');
      if(options.uploadReject)throw Object.assign(new Error('Unsupported file type https://private.example/path?token=secret'),{status:415});
      assert.equal(file.name, artifact.file_name);
      assert.equal(file.type, artifact.mime_type);
      assert.deepEqual(Buffer.from(await file.arrayBuffer()), bytes);
      return {fileId: 'opaque-test'};
    },
    async getFileDownloadUrl({fileId}) { assert.equal(fileId,'opaque-test'); return {downloadUrl: 'https://files.oaiusercontent.com/test-synthetic'}; },
    async sendFollowUpMessage({prompt}) { assert.ok(!prompt.includes('https')); calls.push('followup'); },
  };
  if (options.unsupported) delete host.uploadFile;
  if (options.missingDownloadUrl) delete host.getFileDownloadUrl;
  const nativeCallTool=host.callTool.bind(host);
  if(options.standardOnly)delete host.callTool;
  const listeners={};
  const window = {openai: host, addEventListener(name, fn) {listeners[name]=fn;}};
  if(options.standardBridge){
    window.parent={postMessage(message){
      if(message.id===undefined)return;
      let result;
      if(message.method==='ui/initialize')result={hostCapabilities:{serverTools:{}}};
      else{
        assert.equal(message.method,'tools/call');
        assert.ok(!options.brokenStandardBridge,'must prefer native helper when available');
        result=nativeCallTool(message.params.name,message.params.arguments);
      }
      Promise.resolve(result).then(value=>listeners.message({source:window.parent,
        data:{jsonrpc:'2.0',id:message.id,result:value}}));
    }};
  }
  const context = {window, document: {getElementById: id => elements[id]}, File,
    crypto: webcrypto, atob: value => Buffer.from(value, 'base64').toString('binary'), Uint8Array,setTimeout,clearTimeout};
  vm.runInNewContext(script, context);
  if(options.standardBridge)await new Promise(resolve=>setImmediate(resolve));
  if (options.unsupported || options.missingDownloadUrl) {
    assert.equal(elements.export.disabled, true);
    assert.match(elements.status.textContent, /не предоставляет/);
    assert.equal(calls.length, 0);
    return;
  }
  assert.equal(elements.export.disabled, false);
  const clicking=elements.export.onclick();
  assert.match(elements.status.textContent, /Выполняется/);
  await clicking;
  const finalStatus=elements.status.textContent;
  listeners["openai:set_globals"]();
  assert.equal(elements.status.textContent, finalStatus, 'host refresh must preserve export status');
  if (options.wrongHash || options.publishFails || options.serverReject || options.uploadReject) {
    assert.equal(elements.download.hidden, true);
    assert.ok(!calls.includes('followup'));
    assert.match(elements.status.textContent, /не завершён/);
    if(options.uploadReject){
      assert.match(elements.status.textContent,/\[v6\]/);
      assert.match(elements.status.textContent,/client_upload_failed\/name=Error\/status=415\/category=reported_unsupported_type/);
      assert.ok(!elements.status.textContent.includes('secret'));
      assert.ok(!elements.status.textContent.includes('private.example'));
      assert.ok(!calls.includes('telegram_publish_file'));
    }
    if (options.wrongHash) assert.ok(!calls.includes('uploadFile'));
    if(options.serverReject){assert.match(elements.status.textContent,/probe_url_rejected/);assert.ok(!elements.status.textContent.includes('secret'));assert.ok(!elements.status.textContent.includes('https://'));}
  } else {
    assert.equal(elements.download.hidden, false);
    assert.equal(elements.download.download, artifact.file_name);
    assert.deepEqual(calls, [...Array(Math.ceil(bytes.length/(256*1024))).fill('telegram_file_bytes'), 'uploadFile', 'telegram_publish_file', 'followup']);
  }
}
(async () => {
  await scenario(); await scenario({unsupported: true}); await scenario({wrongHash: true}); await scenario({publishFails: true});
  await scenario({standardBridge:true});
  await scenario({refreshGlobals:true});
  await scenario({refreshGlobals:true,publishFails:true});
  await scenario({serverReject:true});
  await scenario({serverReject:true,standardBridge:true});
  await scenario({audio:true});
  await scenario({audio:true,standardBridge:true});
  await scenario({audio:true,unsupported:true});
  await scenario({audio:true,missingDownloadUrl:true});
  await scenario({missingDownloadUrl:true});
  await scenario({audio:true,uploadReject:true});
  await scenario({audio:true,standardBridge:true,brokenStandardBridge:true});
  await scenario({audio:true,standardBridge:true,standardOnly:true});
  process.stdout.write('17 file card host simulations passed (not real ChatGPT acceptance)\n');
})().catch(error => {process.stderr.write(error.stack+'\n'); process.exit(1);});
