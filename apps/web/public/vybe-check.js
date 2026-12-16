const QUESTIONS = [
  {id:"q1", cat:"reliability", area:"IT reliability", text:"Do computer or network problems interrupt your work?", invert:true,
   rec:"Identify your recurring technology disruptions and what's causing them — frequent interruptions are usually a fixable pattern, not bad luck."},
  {id:"q2", cat:"reliability", area:"Support", text:"Can your employees get help quickly when technology fails?", invert:false,
   rec:"Put a clear, fast support path in place so a small problem doesn't idle a whole team."},
  {id:"q3", cat:"security", area:"Cybersecurity", text:"Are you confident your organization is protected against common cyber threats?", invert:false,
   rec:"Review your cybersecurity basics — updates, passwords, multi-factor sign-in, and staff awareness — before a threat tests them for you."},
  {id:"q4", cat:"security", area:"Backups", text:"Do you know whether your important files can be recovered if something goes wrong?", invert:false,
   rec:"Review your backup and recovery process, and test a restore — a backup you've never tested is a hope, not a plan."},
  {id:"q5", cat:"efficiency", area:"Costs", text:"Do unexpected IT expenses affect your budget?", invert:true,
   rec:"Replace surprise IT bills with a planned approach, so technology costs become predictable instead of emergencies."},
  {id:"q6", cat:"efficiency", area:"Automation", text:"Are employees spending time on repetitive tasks that technology could handle?", invert:true,
   rec:"Explore opportunities for controlled automation of repetitive work, with your policies and human oversight in charge."},
  {id:"q7", cat:"reliability", area:"Equipment", text:"Do you know which computers and systems need updates or replacement?", invert:false,
   rec:"Take inventory of your equipment and its update status, so aging systems are replaced on a plan — not when they fail."},
  {id:"q8", cat:"security", area:"Remote work", text:"Can your staff work securely outside the office?", invert:false,
   rec:"Make remote work secure by default — protected sign-ins and safe connections for staff working from anywhere."},
  {id:"q9", cat:"efficiency", area:"Planning", text:"Does your organization have a technology improvement plan?", invert:false,
   rec:"Write a simple technology improvement plan, even a one-page one, so upgrades happen in the right order for the right reasons."}
];
const CHOICES = [
  {label:"Yes", good:100}, {label:"Sometimes", good:50}, {label:"No", good:0}, {label:"Not Sure", good:25}
];
const CATS = {
  reliability:{name:"Technology reliability"},
  security:{name:"Cybersecurity readiness"},
  efficiency:{name:"Operational efficiency"}
};
const wrap = document.getElementById('questions');
QUESTIONS.forEach((q,i)=>{
  const card=document.createElement('div'); card.className='card';
  const opts=CHOICES.map(c=>`<label><input type="radio" name="${q.id}" value="${c.label}"><span class="chip">${c.label}</span></label>`).join('');
  card.innerHTML=`<div class="qnum">Question ${i+1} · ${q.area}</div><div class="qtext">${q.text}</div><div class="opts">${opts}</div>`;
  wrap.appendChild(card);
});
const form=document.getElementById('check'), btn=document.getElementById('submitBtn');
form.addEventListener('change',()=>{
  const done=QUESTIONS.filter(q=>form.querySelector(`input[name=${q.id}]:checked`)).length;
  document.getElementById('bar').style.width=(done/QUESTIONS.length*100)+'%';
  document.getElementById('progressText').textContent=`${done} of ${QUESTIONS.length} questions answered`;
  btn.disabled = done!==QUESTIONS.length;
  const left=QUESTIONS.length-done;
  document.getElementById('helperText').textContent = left
    ? `${left} more ${left===1?'question':'questions'} to answer before you can see your results. Question 10 is optional.`
    : 'All set. Question 10 is optional.';
});
function score(q, label){
  const base = CHOICES.find(c=>c.label===label).good;
  return q.invert ? 100-base : base;
}
function band(s){ return s>=75 ? ["Healthy","#1a7f4b"] : s>=50 ? ["Needs Attention","#b7791f"] : ["At Risk","#b42318"]; }

function pickRoute(x){
  // One program, in priority order. Every route explains itself from the visitor's own answers.
  if(x.orgType==='Home / family')
    return {name:'ProofOS Home — free for your household', why:'You are checking the technology at home, so a business program is the wrong fit. ProofOS Home looks after your family\'s computers and is free for up to 25 devices, no card needed.', next:'Next step: set up ProofOS Home, or use the follow-up below if you would rather talk to a person.', url:'https://proofos.itechsmart.dev/app?kind=home', cta:'Start ProofOS Home Free'};
  if(x.orgType==='Nonprofit')
    return {name:'Free VYBE Pilot — for qualifying nonprofits', why:'You told us you are a nonprofit, so the paid programs are not the first door. The pilot lets a qualifying nonprofit prove VYBE on its own systems first, subject to confirmed eligibility and pilot terms.', next:'Next step: use the follow-up form below and tick the nonprofit box — iTechSmart will send the pilot application information.', url:'https://www.itechsmart.dev/contact', cta:'Start with iTechSmart'};
  if(x.orgType==='City / county government')
    return {name:'Government Zero-Trust (iTechSmart Suite)', why:'You are a government organization, and government buyers need policy-gated fixes and audit-ready evidence, not a generic IT package. This is the bundle iTechSmart builds for federal, state and local agencies.', next:'Next step: review the government bundle, then book a technology briefing through iTechSmart.', url:'https://www.itechsmart.dev/gov', cta:'See the Government Program'};
  if(x.orgType==='Healthcare')
    return {name:'Healthcare Data & Ops (iTechSmart Suite)', why:'Healthcare runs on clinical systems that cannot go down and data that must stay protected. This bundle is built for that: reliability first, with compliance evidence for every action.', next:'Next step: review the healthcare bundle, then book a walkthrough on a scoped slice of your environment.', url:'https://www.itechsmart.dev/suite', cta:'See the Healthcare Program'};
  if(x.orgType==='IT provider / MSP')
    return {name:'MSP Starter (iTechSmart Suite)', why:'You support other organizations, so your problem is ticket volume across many clients at once. This bundle is multi-tenant, with governed fixes and a receipt for every action you can show your clients.', next:'Next step: review the MSP bundle and its adoption path — manual, then approval-based, then autonomous.', url:'https://www.itechsmart.dev/suite', cta:'See the MSP Program'};
  if(x.flags.length)
    return {name:'Pulse — free 60-second security scan', why:'Your answers flagged '+x.flags.join(' or ')+' as a real gap. Before anyone sells you a program, get proof: Pulse is iTechSmart\'s free scan — it finds something real and hands you a receipt you can verify yourself.', next:'Next step: run the free Pulse scan. If it confirms the gap, the follow-up below connects you to a person about fixing it.', url:'https://www.itechsmart.dev/pulse', cta:'Run the Free Pulse Scan'};
  if(x.catScores.reliability<50 || x.overall<50)
    return {name:'Consulting — 30 Days From Chaos to Stabilization', why:'Your reliability answers say technology problems are interrupting the work itself. That is exactly what this engagement is for: stabilize first, in 30 days, then modernize, secure and automate.', next:'Next step: book the consultation through iTechSmart — a live walkthrough on your environment, not a sales deck.', url:'https://www.itechsmart.dev/consulting', cta:'See the 30-Day Stabilization'};
  if(x.size==='51–200' || x.size==='More than 200')
    return {name:'Enterprise Core (iTechSmart Suite)', why:'At your size, with your efficiency answers, the gain is in governed automation across all your systems at once — one control plane, approvals before anything runs, and a receipt for every action.', next:'Next step: review the Enterprise Core bundle, then book a walkthrough on a scoped slice of your environment.', url:'https://www.itechsmart.dev/suite', cta:'See Enterprise Core'};
  if(x.overall>=75)
    return {name:'Stay the course — verify with Pulse, re-check in 6 months', why:'Your answers describe a healthy setup, and the honest recommendation is not to buy a program you may not need. Verify the picture with the free Pulse scan, and re-take this check when something changes.', next:'Next step: run the free Pulse scan as an independent proof point. No follow-up needed unless it surprises you.', url:'https://www.itechsmart.dev/pulse', cta:'Verify with the Free Pulse Scan'};
  return {name:'A 20-minute UAIO walkthrough with iTechSmart', why:'Your answers show a mixed picture — no single emergency, and no clean bill of health. The right next step is a short, live look at your actual environment before anyone recommends a program.', next:'Next step: book the walkthrough on our contact page. You leave with verifiable receipts from your own systems, whether or not you go further.', url:'https://www.itechsmart.dev/contact', cta:'Book a Walkthrough (contact us)'};
}
let lastResult=null;
form.addEventListener('submit',e=>{
  e.preventDefault();
  const perCat={reliability:[],security:[],efficiency:[]};
  const weak=[];
  QUESTIONS.forEach(q=>{
    const label=form.querySelector(`input[name=${q.id}]:checked`).value;
    const s=score(q,label); perCat[q.cat].push(s);
    weak.push({s, rec:q.rec, area:q.area, id:q.id});
  });
  const catScores={}; let all=[];
  for(const k in perCat){ catScores[k]=Math.round(perCat[k].reduce((a,b)=>a+b,0)/perCat[k].length); all=all.concat(perCat[k]); }
  const overall=Math.round(all.reduce((a,b)=>a+b,0)/all.length);
  const [bandLabel]=band(overall);
  document.getElementById('bandText').textContent=bandLabel;
  document.getElementById('bandText').style.color=band(overall)[1];
  document.getElementById('overallText').textContent=`Overall technology health: ${overall}/100`;
  document.getElementById('scoreCards').innerHTML=Object.keys(CATS).map(k=>{
    const s=catScores[k],[,color]=band(s);
    return `<div class="score"><h3>${CATS[k].name}</h3><div class="num" style="color:${color}">${s}<span style="font-size:16px;color:var(--muted)">/100</span></div><div class="bar"><div style="width:${s}%;background:${color}"></div></div></div>`;
  }).join('');
  const REDFLAG={q3:'cybersecurity protection',q4:'backup and recovery'};
  weak.forEach(w=>{ if(REDFLAG[w.id] && w.s<50) w.rank=w.s-100; else w.rank=w.s; });
  weak.sort((a,b)=>a.rank-b.rank);
  const top=weak.slice(0,3);
  const flags=weak.filter(w=>REDFLAG[w.id] && w.s<50);
  document.getElementById('priorityList').innerHTML=top.map(w=>`<li>${w.rec}</li>`).join('');
  const fb=document.getElementById('flagBanner');
  if(flags.length){ fb.style.display='block'; fb.innerHTML='<strong>One answer needs attention first:</strong> you answered <em>'+flags.map(f=>f.area.toLowerCase()).join(' and ')+'</em> in a way that suggests a real gap. Whatever else the scores say, start there — it is priority #1 below.'; }
  else { fb.style.display='none'; }
  const q10=document.getElementById('q10').value.trim();
  document.getElementById('priorityEcho').innerHTML=q10?`You told us the problem you most want solved is: <em>“${q10.replace(/</g,'&lt;')}”</em> — that's where a first conversation should start.`:'';
  const route=pickRoute({orgType:document.getElementById('orgType').value, size:document.getElementById('orgSize').value,
    catScores, overall, flags:flags.map(f=>f.area.toLowerCase())});
  document.getElementById('routeName').textContent=route.name;
  document.getElementById('routeWhy').textContent=route.why;
  document.getElementById('routeNext').textContent=route.next;
  const rb=document.getElementById('routeBtn'); rb.textContent=route.cta; rb.href=route.url;
  lastResult={overall,bandLabel,catScores,q10,top:top.map(w=>w.area),route:route.name};
  const r=document.getElementById('results'); r.style.display='block';
  r.scrollIntoView({behavior:'smooth'});
});
let sending=false;
document.getElementById('followUpBtn').addEventListener('click',async e=>{
  e.preventDefault();
  if(!lastResult || sending) return;
  const val=id=>document.getElementById(id).value.trim();
  const status=document.getElementById('sendStatus'), button=e.currentTarget;
  const name=val('fName'), org=val('fOrg'), email=val('fEmail'), np=document.getElementById('fNonprofit').checked;
  if(name.length<2){ status.textContent='Please enter your name.'; document.getElementById('fName').focus(); return; }
  if(!/^\S+@\S+\.\S+$/.test(email)){ status.textContent='Please enter your email address.'; document.getElementById('fEmail').focus(); return; }
  if(!document.getElementById('fConsent').checked){ status.textContent='Please tick the box so we may contact you.'; document.getElementById('fConsent').focus(); return; }
  const lines=[`VYBE Check results`,`Recommended program: ${lastResult.route}`,`Overall: ${lastResult.overall}/100 (${lastResult.bandLabel})`,
    `Reliability: ${lastResult.catScores.reliability}/100`,`Cybersecurity: ${lastResult.catScores.security}/100`,`Efficiency: ${lastResult.catScores.efficiency}/100`,
    `Top priorities: ${lastResult.top.join('; ')}`];
  const ot=val('orgType'), os=val('orgSize');
  if(ot) lines.push(`Organization type: ${ot}`); if(os) lines.push(`Organization size: ${os}`);
  if(lastResult.q10) lines.push(`Problem I most want solved: ${lastResult.q10.slice(0,2500)}`);
  if(np) lines.push(`NONPROFIT: Please send information on applying for a free VYBE pilot.`);
  sending=true; status.textContent='Sending…';
  try{
    const r=await fetch('/v1/leads',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name,email,company:org,message:lines.join('\n'),consent:true,fax:val('fFax'),source:'vybe-check'})});
    if(!r.ok) throw new Error(r.status);
    status.textContent='Thank you. Your results are with iTechSmart and a person will reply within one business day.';
    button.style.display='none';
  }catch(err){
    sending=false;
    status.textContent='That did not send. Try again in a minute, or ';
    const link=document.createElement('a');
    link.href='mailto:sales@itechsmart.dev?subject='+encodeURIComponent('VYBE Check: follow-up request')+'&body='+encodeURIComponent(lines.concat(`Name: ${name}`,`Organization: ${org}`).join('\n'));
    link.textContent='email your results instead.';
    status.appendChild(link);
  }
});
