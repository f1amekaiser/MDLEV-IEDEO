const {groth16} = require('snarkjs');
const fs = require('node:fs');
async function main() {
  const data = JSON.parse(fs.readFileSync(0,'utf8'));
  const key = JSON.parse(fs.readFileSync('runtime/zk/verification.json','utf8'));
  if (data.input) {
    const {proof,publicSignals} = await groth16.fullProve(data.input,
      'runtime/zk/application_js/application.wasm','runtime/zk/application.zkey',undefined,undefined,{singleThread:true});
    if (!await groth16.verify(key,publicSignals,proof)) throw Error();
    return {proof,signals:publicSignals};
  }
  return await groth16.verify(key,data.signals,data.proof);
}
main().then(value=>process.stdout.write(JSON.stringify(value),()=>process.exit(0))).catch(()=>process.exit(1));
