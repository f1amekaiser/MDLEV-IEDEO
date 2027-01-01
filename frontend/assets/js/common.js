async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {
    method: 'POST', headers: {'Content-Type':'application/json','X-MDLEV':'browser'},
    body: JSON.stringify(data)
  });
  if (response.status === 401 && path !== '/login') location.replace('/login');
  const value = await response.json();
  if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : 'Check your inputs and try again.');
  return value;
}
const el = id => document.getElementById(id);
function report(error) { el('notice').textContent = error.message; }
if (el('login')) {
  el('login').onsubmit = async e => {
    e.preventDefault();
    try {
      const result = await api('/login', Object.fromEntries(new FormData(e.target)));
      sessionStorage.clear();
      location.replace(result.home);
    } catch(error) { report(error); }
  };
} else {
  el('logout').onclick = async () => {
    try {
      await api('/logout', {});
      sessionStorage.clear();
      location.replace('/login');
    } catch(error) { report(error); }
  };
  window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
}
const fields = [
  ['minimum_average_monthly_income','Average monthly income','≥','₹'],
  ['minimum_income_consistency','Income consistency','≥','%'],
  ['maximum_emi_to_income_ratio','EMI / income','<','%'],
  ['maximum_nsf_count','Bounced payments','≤',''],
  ['minimum_account_balance','Minimum balance','≥','₹']
];
let catalog;
function describe(name) {
  const p = catalog?.[name];
  if (!p) return '';
  return fields.filter(([key]) => p[key] != null).map(([key,title,op,unit]) =>
    [title, op === '<' ? p.emi_ratio_operator : op, (unit==='₹'?'₹':'')+p[key].toLocaleString('en-IN')+(unit==='%'?'%':'')].join(' ')
  ).join(' · ');
}
async function listPolicies(name) {
  catalog = await api('/policies');
  const select = el('policy');
  select.replaceChildren(...Object.keys(catalog).map(key=>new Option(key.replaceAll('_',' '), key)));
  if (name) select.value = name;
  select.onchange = () => { el('preview').textContent = describe(select.value); };
  select.onchange();
}
