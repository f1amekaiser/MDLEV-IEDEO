// Local development ceremony only. Never reuse these keys for production.
const {execFileSync} = require('node:child_process');
const fs = require('node:fs'), path = require('node:path');
const dir = path.resolve('runtime/zk');
if (fs.existsSync(path.join(dir,'verification.json'))) throw Error('Already provisioned');
fs.mkdirSync(dir,{recursive:true});
const run = (name,...args) => execFileSync(process.execPath,[require.resolve(name),...args],{stdio:'inherit'});
// Resolve includes before invoking the WASM compiler on Windows.
const seen = new Set();
function expand(file) {
  if (seen.has(file)) return '';
  seen.add(file);
  return fs.readFileSync(file,'utf8').replace(/pragma circom [^;]+;/g,'')
    .replace(/include "([^"]+)";/g, (_,f)=>expand(path.resolve(path.dirname(file),f)));
}
process.chdir(dir);
fs.writeFileSync('application.circom','pragma circom 2.0.0;\n'+expand(path.join(__dirname,'application.circom')));
run('circom2/cli.js','application.circom','--wasm','--r1cs');
const cli = path.join(__dirname,'node_modules/snarkjs/build/cli.cjs');
const call = (...args) => run(cli,...args);
const entropy = () => '-e='+require('node:crypto').randomBytes(48).toString('hex');
call('powersoftau','new','bn128','10','start.ptau');
call('powersoftau','contribute','start.ptau','local.ptau',entropy());
call('powersoftau','prepare','phase2','local.ptau','prepared.ptau');
call('groth16','setup','application.r1cs','prepared.ptau','initial.zkey');
call('zkey','contribute','initial.zkey','application.zkey',entropy());
call('zkey','export','verificationkey','application.zkey','verification.json');
