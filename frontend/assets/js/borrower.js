const $=id=>document.getElementById(id),stages=['start','select','approval','fetch','ready','failed'];
let handle=sessionStorage.getItem('flow'),timer,busy=false;
async function post(path,data){
 const r=await fetch('/flow/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-MDLEV':'browser'},body:JSON.stringify(data)});
 const value=await r.json();if(!r.ok)throw Error(typeof value.detail==='string'?value.detail:'Check your input or retry.');return value}
function draw(s){
 const n=stages.indexOf(s.stage);
 stages.forEach((id,i)=>$(id).hidden=i!==n);
 document.querySelectorAll('li').forEach((li,i)=>li.className=n===5?'':i<n?'done':i===n?'current':'');
 $('again').hidden=!handle;$('notice').textContent=s.message||'';
 if(n===1)$('aa').replaceChildren(...s.options.map((x,i)=>new Option(x,i)));
 if(n===2)$('approve').href=s.url;
 if(n===4)$('summary').textContent='Policy: '+s.policy.replaceAll('_',' ')+' · Application '+s.application.slice(0,8);
 if(n===2||n===3){$('notice').textContent=n===2?'Waiting for approval · checking automatically':'Waiting for the bank · checking automatically';timer=setTimeout(()=>run('step'),n===2?5000:4000)}
}
async function run(path,data={handle}){
 if(busy)return;busy=true;clearTimeout(timer);$('retry').hidden=true;$('notice').className='';
 document.querySelectorAll('button').forEach(b=>b.disabled=true);
 $('notice').textContent=path==='discover'?'Checking Setu…':'Checking application…';
 try{const s=await post(path,data);
 if(path==='share'){sessionStorage.setItem('shared',JSON.stringify(s));location.assign('/#shared');return}
 if(s.handle){sessionStorage.removeItem('shared');handle=s.handle;sessionStorage.setItem('flow',handle);$('mobile').value=''}
 draw(s)
 }catch(e){$('notice').className='error';$('notice').textContent=e.message;$('again').hidden=!handle;$('retry').hidden=!handle}
 finally{busy=false;document.querySelectorAll('button').forEach(b=>b.disabled=false)}
}
$('start').onsubmit=e=>{e.preventDefault();run('discover',{mobile:$('mobile').value,policy:$('policy').value})};
$('select').onsubmit=e=>{e.preventDefault();run('step',{handle,choice:Number($('aa').value)})};
$('check').onclick=$('retry').onclick=()=>run('step');$('share').onclick=()=>run('share');
$('again').onclick=()=>{sessionStorage.removeItem('flow');sessionStorage.removeItem('shared');location.reload()};
draw({stage:'start'});if(handle)run('step');
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&handle&&(!$('approval').hidden||!$('fetch').hidden))run('step')});
