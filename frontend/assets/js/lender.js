const $=id=>document.getElementById(id), labels={minimum_income:'Average monthly income',income_consistency:'Income regularity score',emi_ratio:'EMI to income',nsf_limit:'Bounced payments',minimum_balance:'Minimum balance'};
let current,revision=0;
function reset(message,kind=''){revision++;$('status').className=kind;$('status').textContent=message;$('results').hidden=true}
function put(parent,tag,text,cls=''){const el=document.createElement(tag);el.textContent=text;el.className=cls;parent.append(el);return el}
async function verify(test=false){
 if(!current)return;
 reset('Checking issuer, signature, application, policy and expiry…');const seq=revision;
 try{
 const c=structuredClone(current);if(test)c.policy+='-changed';
 const selectedPolicy=$('policy').value;
 const params='?'+new URLSearchParams({application:current.application,policy:selectedPolicy});
 const post=c;
 const v=await api('/verify/attestation'+params,post);if(seq!==revision)return;
 if(!v.valid)return reset(test?'Modified copy rejected. Verify the original to restore results.':'Verification failed. Check the signature, policy and expiry.','bad');
 const d=await api('/verify/zk'+params,post);if(seq!==revision)return;
 reset('✓ Signature verified · Claim results are shown individually.','good');$('results').hidden=false;
 const outcomes=Object.values(v.claims).map(c=>c.result);
 const missing=outcomes.filter(x=>x==='INSUFFICIENT_DATA').length;
 const failed=outcomes.filter(x=>x==='FAIL').length;
 $('status').textContent='Signature verified | '+(failed?failed+(failed===1?' policy check failed':' policy checks failed'):missing?'Review needed':'All enabled checks passed')+(missing?' | '+missing+' checks lack evidence':'');
 $('source').textContent=c.issuer+' / '+c.source;$('expiry').textContent=new Date(c.expires*1000).toLocaleString();
 $('facts').replaceChildren();$('events').replaceChildren();
 for(const [name,rule] of Object.entries(v.claims)){
 const row=put($('facts'),'div','','fact row'),col=put(row,'div',labels[name]||name);
 const unit=['minimum_income','minimum_balance'].includes(name)?'₹':'';
 put(col,'small',rule.operator+' '+unit+rule.threshold.toLocaleString('en-IN')+(name==='emi_ratio'?'%':''));
 put(row,'b',rule.result.replaceAll('_',' '),'tag '+rule.result)}
 $('demo').textContent=d.consistent?(d.cryptographic_proof?'Groth16 proof verified / ':'Signed check only / ')+labels[d.predicate]+' / '+d.result:'No supported threshold proof for this policy or evidence.';
 $('compare').textContent=Object.keys(v.claims).length+' policy checks, 0 transaction rows and 0 exact borrower amounts disclosed.';
 for(const [date,event] of v.events){let row=put($('events'),'div','');put(row,'small',date);put(row,'span',event.replaceAll('_',' '))}
 }catch(e){if(seq===revision)reset(e.message,'bad')}}
function openCredential(c){
 if(!c.signature_b64||!c.application||!c.claims||c.fips||c.metrics)throw Error('Select a signed credential only.');
 current=c;$('ref').textContent=c.application;
 if(!Object.hasOwn(catalog,c.policy))return reset('Publish the matching policy before verification.','bad');
 $('policy').value=c.policy;$('policy').onchange();verify()}
async function load(){
 current=null;reset('Loading...');
 try{
 openCredential(await api('/credential'))
 }catch(e){$('ref').textContent='No credential loaded';reset('No shared credential. Complete the borrower application or open a credential.','bad')}
}
$('load').onclick=load;$('upload').onclick=()=>$('file').click();
$('file').onchange=async e=>{try{const f=e.target.files[0];if(f.size>32768)throw Error('File too large');openCredential(JSON.parse(await f.text()))}catch{current=null;reset('Choose a signed credential JSON file.','bad')}};
$('policy').addEventListener('change',()=>reset('Policy changed. Verify again.'));
$('verify').onclick=()=>verify();
$('tamper').onclick=()=>verify(true);
for(const [key,title,op,unit] of fields){
 const label=put($('thresholds'),'label',title+' '+(op==='<'?'limit':op)+' '+unit);
 const input=put(label,'input','');
 Object.assign(input,{type:'number',min:0,max:unit==='%'?100:unit?1e10:10000,name:key,placeholder:'Off'});
}
$('rules').onsubmit=async event=>{
 event.preventDefault();
 const form=event.target;
 const policy=Object.fromEntries(new FormData(form));
 for(const [key] of fields) policy[key]=policy[key]===''?null:Number(policy[key]);
 if(!fields.some(([key])=>policy[key]!==null))return report(Error('Enter at least one threshold.'));
 try{
   await api('/verifier/policies',policy);
   await listPolicies(policy.profile_name);
   reset('Policy published. Borrowers can now select it.');
   form.reset();
   $('editor').open=false;
   $('notice').textContent=policy.profile_name+' is available.';
 }catch(error){report(error)}
};
$('example').onclick=async()=>{
 try{$('proof').textContent=(await api('/verifier/example')).status}
 catch(error){report(error)}
};
listPolicies().then(()=>load()).catch(report);
