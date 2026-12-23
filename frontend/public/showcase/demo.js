
'use strict';
const $=id=>document.getElementById(id), modal=$('modal');
const roles=[
 ['Patient','HeartPulse','Manage your care','Asha Rao','AR'],
 ['Doctor','Stethoscope','Clinical workspace','Dr Mira Sen','MS'],
 ['Hospital','Hospital','Hospital operations','Lakeview Hospital','LH'],
 ['Laboratory','FlaskConical','Laboratory dashboard','Cedar Diagnostics','CD'],
 ['Pharmacy','Pill','Pharmacy dashboard','Orchid Pharmacy','OP'],
 ['Public health','ChartNoAxesCombined','Public health overview','District health team','DH'],
 ['Admin preview','ShieldCheck','Verification overview','Review simulation','RS']
];
const icon=(id,size=19)=>`<svg class="icon" width="${size}" height="${size}" aria-hidden="true"><use href="/showcase/icons.svg#${id}"></use></svg>`;
const btn=(a,t,i='',cls='primary')=>`<button data-act="${a}" class="${cls}">${i?icon(i,17):''}${t}</button>`;
const tag=(t,kind='green')=>`<span class="tag ${kind}">${t}</span>`;
const bubble=(i,c='blue')=>`<span class="bubble ${c}">${icon(i,22)}</span>`;
const head=(title,sub='')=>`<div class="panelhead"><h2>${title}</h2>${sub}</div>`;
const panel=(title,body,sub='')=>`<section class="panel">${head(title,sub)}${body}</section>`;
const row=(i,title,detail,end='',tone='blue')=>`<div class="row">${bubble(i,tone)}<div class="rowtext"><strong>${title}</strong><small>${detail}</small></div>${end}</div>`;
const openRole=n=>btn('role'+n,roles[n][0]+' view','ArrowUpRight','link');
const fresh=()=>({visit:null,share:false,lab:false,rx:false,checkin:false,review:false,doctor:0,day:0,time:0,area:0,events:[]});
let s=fresh(),role=0,timer;
const docs=[['Dr Mira Sen','Cardiology','MS'],['Dr Dev Patel','General medicine','DP'],['Dr Noor Shah','Dermatology','NS']];
const days=['Mon, 12 Jan','Tue, 13 Jan','Wed, 14 Jan'],times=['09:30 AM','11:00 AM','02:30 PM'];
const detail=()=>s.visit?`${days[s.visit.day]} · ${times[s.visit.time]} IST`:'No appointment booked';
const owner=()=>s.visit?s.visit.doctor:0;
const clinician=()=>docs[owner()][0];
const nav=()=>roles.map(([name,i],n)=>`<button data-act="role${n}" ${n===role?'aria-current="page"':''}>${icon(i)}${name}${n===role?icon('ChevronRight',15):''}</button>`).join('');
const reset=()=>btn('reset','Reset demo','RotateCcw','ghost');
function toast(msg){$('notice').textContent=msg;clearTimeout(timer);timer=setTimeout(()=>$('notice').textContent='',4200)}
function render(){
 const [label,i,title,name,initials]=roles[role];
 $('root').innerHTML=`<aside><div class="brand"><img src="/logo.png" alt="">VRITAN</div>
 <p class="cap">Explore by role</p><nav aria-label="Demo dashboards">${nav()}</nav>
 <div class="asidefoot"><div class="note">${icon('ShieldCheck')}<strong>Fictional data only</strong><small>Changes stay in this tab and clear on refresh.</small></div>
 <a class="external" href="https://vritan-pied.vercel.app/" target="_blank" rel="noopener noreferrer">Live app · Sign in ${icon('ExternalLink',15)}</a></div></aside>
 <div class="workspace"><header><div class="mobilebrand"><img src="/logo.png" alt="">VRITAN</div>
 <button class="demo" data-act="about"><b></b>Interactive demo ${icon('Info',15)}</button>
 <span class="hint">Simulated actions · No real records</span><div class="spacer"></div>${reset()}</header>
 <main><div class="mobile"><button data-act="roles">${icon(i)}${label}<span>Switch role ${icon('ChevronDown',16)}</span></button><small>Fictional data · No real actions</small></div>
 <div class="heading"><div><p class="cap">${label} dashboard</p><h1 tabindex="-1">${title}</h1></div><div class="user"><span>${initials}</span><div><strong>${name}</strong><small>${role===0?'Sample patient · VR-1042':'Simulated workspace'}</small></div></div></div>
 ${role===0?patient():staff()}
 <footer>VRITAN &nbsp; / &nbsp; FFE–TiE prototype &nbsp; · &nbsp; All people, facilities and records are fictional. ${btn('about','How it works','Info','link')}</footer>
 </main></div>`;
}
function visitCard(){
 return `<section class="hero"><div><div class="eyebrow">${icon('CalendarDays',17)} ${s.visit?'Your next visit':'Appointment booking'}</div>
 <h2>${s.visit?clinician():'Find your next appointment'}</h2><p>${s.visit?docs[owner()][1]+' · '+detail():'Choose a specialty, pick a time and see the visit appear in the doctor’s schedule.'}</p>
 <div class="actions">${s.visit?btn('visit','View appointment','CalendarCheck','white')+openRole(1):btn('book','Book appointment','CalendarPlus','white')+btn('assistant','Try assistant','AudioLines','outline')}</div></div>
 <div class="drawing" aria-hidden="true"><svg viewBox="0 0 240 180"><circle cx="135" cy="90" r="78" fill="#fff" opacity=".09"/><circle cx="135" cy="90" r="67" fill="none" stroke="white" stroke-dasharray="3 6" opacity=".4"/><g transform="rotate(-9 125 90)"><rect x="70" y="35" width="120" height="120" rx="18" fill="#12388b" opacity=".4"/><rect x="65" y="28" width="120" height="120" rx="18" fill="#f7fbff"/><path d="M65 65V46Q65 28 83 28H167Q185 28 185 46V65Z" fill="#a9e8ff"/><path d="M91 20V39M159 20V39" stroke="#fff" stroke-width="11" stroke-linecap="round"/><path d="M82 101H102L112 81L126 124L137 95L145 101H167" fill="none" stroke="#2861db" stroke-width="6" stroke-linejoin="round"/></g><circle cx="178" cy="129" r="27" fill="#1bc8a8"/><path d="M166 129l8 8 16-17" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></svg></div></section>`
}
function patient(){
 const shortcuts=[['assistant','AudioLines','Voice assistant','Try a sample conversation','violet'],['share','ShieldCheck','Record access',s.share?'Shared with '+clinician():'Choose who can view','green'],['meds','Pill','Prescriptions',s.rx?'Dispensed · View details':'Ready at pharmacy','orange']];
 return visitCard()+`<div class="quick">${shortcuts.map(([a,i,t,u,c])=>`<button data-act="${a}">${bubble(i,c)}<span><strong>${t}</strong><small>${u}</small></span>${icon('ChevronRight',17)}</button>`).join('')}</div>
 <div class="columns">${panel('Health records',
 row('FileHeart','Visit summary','Lakeview Hospital · 08 Jan',btn('report','View','ChevronRight','link'))+
 row('FlaskConical','Blood count','Cedar Diagnostics · 09 Jan',s.lab?btn('report','View','ChevronRight','link'):tag('In progress','orange'),'green')+
 row('Pill','Prescription','Orchid Pharmacy · 08 Jan',btn('meds','View','ChevronRight','link'),'violet'),tag(s.lab?'3 ready':'2 ready','blue'))}
 ${panel('Explore the care team',`<p>Switch roles to follow the same sample patient.</p><div class="stack">${[1,3,4].map(n=>`<button data-act="role${n}">${icon(roles[n][1])}${['','View doctor schedule','','Publish a lab report','Dispense a prescription'][n]}${icon('ArrowRight',16)}</button>`).join('')}</div>`)}</div>`;
}
const metric=(i,t,value,c)=>`<div class="metric">${bubble(i,c)}<div><small>${t}</small><b>${value}</b></div></div>`;
function staff(){
 let body='',stats=[],tip='';
 const appt=s.visit?row('CalendarCheck','Asha Rao · Telemedicine',detail()+' · '+clinician(),tag(s.checkin?'Checked in':'Confirmed')):row('CalendarDays','No sample visit yet','Book as Asha to see the visit here.',openRole(0));
 const access=row('ShieldCheck','Asha Rao’s records',s.share?'Access granted to '+clinician():'Consent required',s.share?btn('report','Open summary','FileText','secondary'):btn('shareInfo','How to share','LockKeyhole','secondary'),'green');
 if(role===1){
   stats=[['CalendarDays','Booked visits',s.visit?1:0],['Users','Patients in queue',s.checkin?1:0,'green'],['FileHeart','Shared charts',+s.share,'violet']];
   tip='See the patient’s booking here. Asha controls access to her sample records.';
   body=panel('Appointment schedule',appt,openRole(0))+panel('Patient access',access,tag('Consent control','blue'))
 }else if(role===2){
   stats=[['Hospital','Branches',2],['Stethoscope','Specialists',3,'green'],['CalendarCheck','Visits booked',+!!s.visit,'violet']];
   tip='Explore Lakeview’s departments and check in a patient after booking a visit.';
   body=panel('Front desk',appt+(s.visit&&!s.checkin?btn('checkin','Simulate check-in','CircleCheck'):''))
     +panel('Department directory',docs.map(([name,spec],n)=>row('Stethoscope',spec,name+' · '+(n===2?'East':'Central')+' branch',btn('special'+n,'View','ChevronRight','link'))).join(''))
 }else if(role===3){
   stats=[['FlaskConical','Samples received',1],['Clock3','Awaiting release',s.lab?0:1,'orange'],['FileCheck','Reports released',+s.lab,'green']];
   tip='Release a fictional report and see the patient’s record update instantly.';
   body=panel('Sample processing',row('TestTube2','Complete blood count','Asha Rao · Sample LAB-021',tag(s.lab?'Released':'Reviewed',s.lab?'green':'blue'),'green')+
   `<div class="entry"><p>Sample collected → Quality checked → ${s.lab?'Report published':'Ready for release'}</p>${s.lab?openRole(0):btn('labPreview','Review and release','FileCheck')}</div>`)
 }else if(role===4){
   stats=[['Pill','Prescriptions',1],['Clock3','Awaiting pickup',s.rx?0:1,'orange'],['PackageCheck','Dispensed',+s.rx,'green']];
   tip='Review a sample prescription, then mark it as collected to update Asha’s dashboard.';
   body=panel('Prescription queue',row('Pill','Asha Rao · RX-018','Lakeview Hospital · 08 Jan',tag(s.rx?'Dispensed':'Ready'))+`<div class="entry">${s.rx?openRole(0):btn('meds','Review prescription','FileText')}</div>`)
 }else if(role===5){
   const counts=[[24,31,22,38,29,42,36],[11,16,9,20,15,22,17],[13,15,13,18,14,20,19]][s.area];
   stats=[['ChartNoAxesCombined','Visits this week',counts.reduce((a,b)=>a+b)],['Hospital','Facilities',s.area?1:2,'green'],['Activity','Peak daily visits',Math.max(...counts),'violet']];
   tip='Compare weekly utilisation across two fictional regions. Only aggregate figures are shown.';
   body=panel('Outpatient visits',`<div class="actions filters">${['All regions','Central','East'].map((x,n)=>btn('area'+n,x,'',s.area===n?'primary':'secondary')).join('')}</div><div class="chart">${counts.map((v,n)=>`<div><b>${v}</b><svg width="37" height="${v*3}" aria-hidden="true"><rect rx="5" width="100%" height="100%" fill="${v===Math.max(...counts)?'#0b9d86':'#719af4'}"/></svg><small>${['Mon','Tue','Wed','Thu','Fri','Sat','Sun'][n]}</small></div>`).join('')}</div>`,tag('Sample week','blue'))
 }else{
   stats=[['Files','Applications',1],['Clock3','Pending',s.review?0:1,'orange'],['ShieldCheck','Reviewed',+s.review,'green']];
   tip='Practice a review with a fictional application. This preview has no administrative privileges.';
   body=panel('Registration queue',row('ClipboardCheck','Dr Kavya Iyer','Fictional application · DEMO-007',tag(s.review?'Reviewed':'Pending',s.review?'green':'orange'))+`<div class="entry">${btn('review','View application','Files')}</div>`)
 }
 return `<div class="intro">${bubble(roles[role][1])}<div><strong>${role===1?clinician():roles[role][3]}</strong><p>${tip}</p></div></div><div class="quick">${stats.map(x=>metric(...x)).join('')}</div><div class="stack wide">${body}${role!==5?panel('Demo activity',s.events.length?s.events.slice(0,4).map(x=>row('CircleCheck',x,'In this tab only','','green')).join(''):'<p>Actions you try across the sample workspaces will appear here.</p>',openRole(0)):''}</div>`
}

function show(title,html){
 modal.innerHTML=`<div class="panelhead"><h2 id="dialog-title">${title}</h2><button class="x" data-act="close" aria-label="Close">${icon('X')}</button></div>${html}<small class="disclaimer">${icon('ShieldCheck',15)}Simulation only · No data leaves this demo</small>`;
 if(!modal.open)modal.showModal();modal.scrollTop=0
}
const choices=(label,field,values)=>`<h3>${label}</h3><div class="choices">${values.map((x,n)=>`<button data-act="${field}${n}" aria-pressed="${s[field]===n}">${x}</button>`).join('')}</div>`;
function book(){
 if(s.visit)return action('visit');
 show('Book a sample visit',`<p>Telemedicine · Lakeview Hospital · Fictional calendar</p>
 ${choices('1. Select a specialist','doctor',docs.map(([n,t])=>`${t}<small>${n}</small>`))}
 ${choices('2. Choose a day','day',days)}${choices('3. Select a time · IST','time',times)}
 <div class="entry"><strong>${docs[s.doctor][0]} · ${days[s.day]} · ${times[s.time]}</strong><p>No payment or real reservation.</p></div>
 ${btn('confirm','Confirm demo booking','CalendarCheck','primary full')}`)
}
function assistant(reply='I can help you find a specialist, check your appointment or look up sample reports.'){
 show('VRITAN voice assistant',`<p>Simulated conversation · Choose a prompt. Microphone and live AI are off.</p><div class="reply">${bubble('AudioLines','violet')}<strong>${reply}</strong></div><div class="stack">
 ${btn('askDoctor','Find a cardiologist','Stethoscope','secondary')}
 ${btn('askVisit','When is my next visit?','CalendarDays','secondary')}
 ${btn('askLab','Is my report ready?','FlaskConical','secondary')}</div><div class="entry">${s.visit?btn('visit','My visit','CalendarCheck'):btn('special0','See cardiology slots','CalendarDays')} ${s.lab?btn('report','View report','','link'):''}</div>`)
}
const results=()=>`<div class="results">${row('FlaskConical','Haemoglobin','Fictional lab value','13.6 g/dL','green')}${row('Activity','White blood cells','Fictional lab value','6.8 × 10³/µL')}</div>`;
function record(msg){
 s.events.unshift(msg);modal.close();render();toast(msg)
}
function action(a){
 const n=Number(a.slice(-1));
 if(/^role[0-6]$/.test(a)){role=n;modal.close();render();window.scrollTo(0,0);document.querySelector('h1').focus({preventScroll:true});return}
 if(/^special[0-2]$/.test(a)){s.doctor=n;return book()}
 if(/^(doctor|time|day)[0-2]$/.test(a)){s[a.slice(0,-1)]=n;return book()}
 if(/^area[0-2]$/.test(a)){s.area=n;return render()}
 switch(a){
 case 'roles':return show('Explore by role',`<nav>${nav()}</nav><a class="external" href="https://vritan-pied.vercel.app/" target="_blank" rel="noopener noreferrer">Live app · Sign in ${icon('ExternalLink',15)}</a>`);
 case 'close':return modal.close();
 case 'about':return show('Explore VRITAN',`<p>This public prototype uses fictional people and a sample week. It has no connection to patient records or live accounts.</p>${row('CalendarDays','1. Book a visit','Choose a specialist and a sample time.')}${row('ShieldCheck','2. Share a record','Grant access, then switch to Doctor.')}${row('FlaskConical','3. Publish a lab result','Switch back to Patient to see the update.')}<p>Reset or refresh to start over. The separate live application requires authentication.</p>${btn('role0','Explore as patient','ArrowRight')}`);
 case 'book':return book();
 case 'confirm':
   if(s.visit)return;
   s.visit={doctor:s.doctor,day:s.day,time:s.time};s.checkin=false;
   if(s.doctor!==0)s.share=false;
   record('Demo appointment confirmed');return action('visit');
 case 'visit':return show('Appointment confirmed',`<p>${tag('Demo visit')} &nbsp; Telemedicine · Asha Rao</p>${row('CalendarDays',clinician(),detail())}<p>Switch to the doctor dashboard to see this booking, or simulate check-in from Hospital.</p><div class="actions">${btn('role1','View as doctor','Stethoscope')}${btn('cancel','Cancel demo visit','','secondary')}</div>`);
 case 'cancel':s.visit=null;s.checkin=false;s.share=false;return record('Demo visit cancelled and access cleared');
 case 'checkin':if(s.visit){s.checkin=true;record('Asha checked in for her visit')}return;
 case 'share':return show('Record access',`<p>Choose whether ${clinician()} can open Asha’s fictional summary in this demo. Access ends when you revoke it or reset the demo.</p>${row('FileHeart','Visit summary','Includes released lab results',tag(s.share?'Shared':'Private'))}<div class="actions">${btn('toggle',s.share?'Revoke access':'Grant access','ShieldCheck')}${openRole(1)}</div>`);
 case 'toggle':s.share=!s.share;return record(s.share?'Record shared with '+clinician():'Record access revoked');
 case 'shareInfo':return show('Patient permission required',`<p>Switch to Patient, open Record access and select Grant access. Then return to Doctor.</p>${btn('role0','Go to patient','HeartPulse')}`);
 case 'report':
   if(role===1&&!s.share)return action('shareInfo');
   return show('Asha Rao · Sample record',`<p>08 Jan · Lakeview Hospital</p>${row('FileHeart','Routine follow-up','Sample visit summary · Record VR-1042')}<h3>Laboratory report</h3>${s.lab?results():`<p>Blood count in progress. Publish it from Laboratory.</p>${openRole(3)}`}`);
 case 'labPreview':return show('Review blood count',`<p>LAB-021 · Sample results for Asha Rao</p>${results()}${btn('publish','Publish demo report','FileCheck')}`);
 case 'publish':s.lab=true;return record('Blood count released to patient');
 case 'meds':return show('Prescription · RX-018',`<p>Asha Rao · 08 Jan · Fictional prescription</p>${row('Pill','Sample medicine A','Orchid Pharmacy · 1 pack',tag(s.rx?'Dispensed':'Ready'),'violet')}<p>Illustration only. No medication will be supplied.</p>${role===4&&!s.rx?btn('dispense','Simulate dispensing','PackageCheck'):openRole(s.rx?0:4)}`);
 case 'dispense':s.rx=true;return record('Sample prescription dispensed');
 case 'review':return show('Fictional review',`<p>Dr Kavya Iyer · DEMO-007</p>${row('FileCheck','Sample licence','Illustrative document',tag('Checked'))}${row('UserRound','Demo identity','No real ID or account',tag('Matched'))}<p>This records a local review only. No account is approved or granted access.</p>${s.review?tag('Reviewed'):btn('reviewed','Mark as reviewed','ClipboardCheck')}`);
 case 'reviewed':s.review=true;return record('Sample application reviewed');
 case 'assistant':return assistant();
 case 'askDoctor':return assistant(s.visit?'Dr Mira Sen offers cardiology visits. You already have a booking in this demo.':'Dr Mira Sen has cardiology openings at 09:30 AM, 11:00 AM and 02:30 PM IST. Choose a slot below.');
 case 'askVisit':return assistant(s.visit?`${clinician()} · ${detail()}`:'No sample visit yet. Choose a cardiology slot to try a booking.');
 case 'askLab':return assistant(s.lab?'Your blood count is ready. Open the report below.':'Your blood count is in progress. Switch to Laboratory to release it.');
 case 'reset':return show('Reset this demo?',`<p>Clear the changes made in this tab and return to the sample patient.</p><div class="actions">${btn('clear','Reset demo','RotateCcw')}${btn('close','Keep exploring','','secondary')}</div>`);
 case 'clear':s=fresh();action('role0');toast('Demo reset');return
 }
}
document.addEventListener('click',e=>{const target=e.target.closest('[data-act]');if(target)action(target.dataset.act)});
render();
