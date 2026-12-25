/* Updates and diagnostics */
;(()=>{
 const dlg=document.createElement('dialog');dlg.id='aboutDesk';dlg.className='hub';dlg.setAttribute('aria-label','About DeskPilot');
 dlg.innerHTML='<header><strong class="grow">About DeskPilot</strong><button id="aboutClose">Close</button></header>'+
 '<section><h2 id="aboutVersion"></h2><div class="hrow"><button class="primary" id="checkRelease">Check for updates</button><button id="viewReleases">Open GitHub releases</button></div>'+
 '<small id="releaseResult" role="status">Checks GitHub only when requested. Updates are installed manually.</small>'+
 '<h3>Conversation storage</h3><p id="storeStatus"></p><small id="storeFile"></small>'+
 '<details><summary>Local diagnostics</summary><small id="logFile"></small><pre id="logEntries"></pre><button id="refreshLog">Refresh</button></details></section>';
 document.body.append(dlg);
 const refresh=async()=>{
  const x=await call('desktop_info','status');
  if(!x||x.error||!dlg.open)return;
  $('aboutVersion').textContent='DeskPilot '+x.version;
  $('storeStatus').textContent=x.database?'SQLite · '+x.count+' conversations · '+(x.errorType?'JSON copy failed ('+x.errorType+')':x.pending?'JSON copy follows when DeskPilot is idle':'JSON copy up to date'):'JSON storage';
  $('storeFile').textContent=x.database||'';
  $('logFile').textContent=x.path||'Diagnostics unavailable.';
  $('logEntries').textContent=[...(x.entries||[])].reverse().join('\n')||'No events yet.';
 };
 $('t-ver').onclick=()=>{dlg.showModal();refresh()};
 $('refreshLog').onclick=refresh;
 $('checkRelease').onclick=async()=>{
  $('checkRelease').disabled=true;$('releaseResult').textContent='Checking GitHub…';
  const x=await call('desktop_info','check');
  $('checkRelease').disabled=false;
  $('releaseResult').textContent=(x?.message||'Check failed.')+(x?.latest?' · Latest release '+x.latest:'')
 };
 $('viewReleases').onclick=async()=>{
  const r=await call('desktop_info','releases');
  if(!r?.opened)$('releaseResult').textContent='Visit https://github.com/shuhdonk/DeskPilot/releases'
 };
 dlg.onkeydown=e=>e.stopPropagation();$('aboutClose').onclick=()=>dlg.close()
})();

