'use strict';
state.chatJobs=new Set();
state.connected=false;
state.connectPending=false;
let conversationUpdated=null, conversationTitle='', historyPoll=null;
const intro=$('chat').querySelector('.assistant-intro');
const toolLabels={list_media:'查看素材',scan_episodes:'读取目录与镜头顺序',process_episodes:'创建剪辑任务',get_batch_status:'查询剪辑进度',add_clip:'添加镜头',add_subtitle:'添加文字',auto_subtitle_from:'识别对白字幕',set_canvas:'设置画幅',set_background:'设置背景',set_bgm:'添加配乐',render:'导出视频',get_status:'查看时间线',clear:'新建时间线'};
function openConfig(){if(state.busy)return toast('当前指令仍在执行，请完成后切换模型');$('configDialog').showModal();}
$('apiSettings').onclick=openConfig;
$('closeConfig').onclick=()=>$('configDialog').close();
$('configForm').onsubmit=e=>{
 e.preventDefault();if(!$('configForm').reportValidity())return;
 const base=$('baseUrl').value.trim(),model=$('llmModel').value.trim();
 if(!/^https?:\/\//i.test(base)||!model)return toast('请填写有效的 API 地址和模型名称');
 state.config=true;state.connectPending=true;local.set('fenjing.baseUrl',base);local.set('fenjing.model',model);
 $('configDialog').close();showPage('chat');syncConversation();toast('API 配置已应用，发送指令时连接模型');$('chatInput').focus();
};
function message(kind,text){
 $('chat').querySelector('.assistant-intro')?.remove();
 const div=document.createElement('div');div.className='message '+kind;div.textContent=text;$('chat').append(div);scrollChat();return div;
}
function scrollChat(){$('chat').scrollTop=$('chat').scrollHeight;}
function toolMessage(ev){
 const details=document.createElement('details');details.className='message tool tool-call';
 const summary=document.createElement('summary');summary.textContent=toolLabels[ev.name]||ev.name;
 const pre=document.createElement('pre');pre.textContent=JSON.stringify(ev.args||{},null,2);
 details.append(summary,pre);$('chat').append(details);scrollChat();
}
intro.addEventListener('click',event=>{const button=event.target.closest('.prompt');if(button){$('chatInput').value=button.textContent;$('chatInput').focus();}});
function syncConversation(){
 $('chatDirectory').value=$('directory').value;$('chatOutputDir').value=$('outputDir').value;$('chatRecursive').checked=$('recursive').checked;
 $('chatRecentProjects').innerHTML=$('recentProjects').innerHTML;
 if(state.project){$('chatRecentProjects').value=state.project.id;$('chatProjectSummary').textContent=state.project.episodes.length+' 集 · '+state.project.total_clips+' 个镜头'+(state.project.unmatched.length?' · '+state.project.unmatched.length+' 个其他命名视频':'')+'，已供对话读取。';}
 else $('chatProjectSummary').textContent='未添加工作目录，也可以在对话框添加单个文件。';
 const scope=$('chatEpisodeScope'),episodes=selectedEpisodes();
 scope.hidden=!state.project?.episodes.length;
 const shown=episodes.slice(0,12).join('、');
 scope.textContent=episodes.length?'默认剪辑范围：第 '+shown+(episodes.length>12?' 等':'')+' 集（共 '+episodes.length+' 集）':'未勾选集数。请在对话中指定集数或说“剪全部”。';
 const ready=state.config||state.connected;
 $('apiStatus').textContent=state.connected&&!state.connectPending?'当前会话已连接':state.config?'已配置 · '+$('llmModel').value:'尚未配置 API';
 $('apiStatus').classList.toggle('connected',ready);
 $('conversationTitle').textContent=conversationTitle||'对话剪辑';
 $('chatOptionsSummary').textContent=($('subtitles').checked?'识别字幕':'不识别字幕')+' · '+($('canvas').value==='source'?'跟随素材画幅':$('canvas').value)+' · '+($('bgmDir').value?'配乐参考音量 '+$('ratio').value+'%':'保留原声')+($('dialogueBook').value&&$('dialogueCorrection').checked?' · 台词本纠错':'')+'。也可以直接在对话里提出修改。';
}
window.syncConversation=syncConversation;
$('chatSettings').onclick=()=>showPage('episodes');$('chatAllTasks').onclick=()=>showPage('jobs');
$('chatDirectory').oninput=()=>{$('directory').value=$('chatDirectory').value;};
$('chatRecursive').onchange=()=>{$('recursive').checked=$('chatRecursive').checked;};
$('chatOutputDir').oninput=()=>{$('outputDir').value=$('chatOutputDir').value;};
$('chatOutputDir').onchange=()=>{savePrefs();invalidateSession();};
async function attachChatDirectory(announce=true){
 const directory=$('chatDirectory').value.trim();if(!directory)throw Error('请先选择或填写素材工作目录');
 $('directory').value=directory;$('recursive').checked=$('chatRecursive').checked;
 const project=await api('/api/drama/projects',{directory,recursive:$('recursive').checked});
 showProject(project);$('episodeDetails').open=false;await recentProjects();syncConversation();
 if(announce)message('notice','已读取工作目录：'+project.directory+'\n'+project.total_clips+' 个已分集镜头，'+project.unmatched.length+' 个其他命名视频。现在可以告诉我怎么剪。');
 return project;
}
$('chatAttach').onclick=async()=>{const b=$('chatAttach');b.disabled=true;try{await attachChatDirectory()}catch(e){toast(e.message)}finally{b.disabled=state.busy;}};
$('chatRecentProjects').onchange=async e=>{if(!e.target.value)return;try{showProject(await api('/api/drama/projects/'+e.target.value));$('episodeDetails').open=false;syncConversation();}catch(err){toast(err.message)}};
for(const [button,target]of [['chatChooseFolder','chatDirectory'],['chatChooseOutput','chatOutputDir']])$(button).onclick=async()=>{
 const b=$(button);b.disabled=true;try{const r=await api('/api/drama/choose-folder',{});if(r.directory){$(target).value=r.directory;if(target==='chatDirectory')await attachChatDirectory();else{$('outputDir').value=r.directory;savePrefs();syncConversation();}}}catch(e){toast(e.message)}finally{b.disabled=state.busy;}
};
function jobContent(job){
 const pct=progressOf(job),p=job.progress||{};
 const stage=isActive(job)?((p.episode?'第 '+p.episode+' 集 · ':'')+(stages[p.stage]||job.message)):job.message;
 return '<div class="chat-job-title"><strong>'+esc(jobTitle(job))+'</strong><span class="status '+esc(job.status)+'">'+esc(labels[job.status]||job.status)+'</span></div><p class="hint">'+esc(stage)+'</p><div class="progress"><i style="width:'+pct+'%"></i></div><div class="chat-job-actions"><span>'+pct+'%</span><button class="subtle" data-chat-job="'+job.id+'">查看任务 / 成片 →</button></div>';
}
function bindJobLinks(root){root.querySelectorAll('[data-chat-job]').forEach(b=>b.onclick=()=>{state.jobId=b.dataset.chatJob;showPage('task');});}
function renderConversationJobs(){
 const jobs=state.jobs.filter(j=>state.chatJobs.has(j.id));
 $('chatTaskList').innerHTML=jobs.length?jobs.slice().reverse().slice(0,4).map(j=>'<article class="chat-job">'+jobContent(j)+'</article>').join(''):'<p class="hint">对话提交的任务会在这里显示进度；历史任务在“全部任务”中。</p>';
 bindJobLinks($('chatTaskList'));
 $('chat').querySelectorAll('[data-live-job]').forEach(box=>{const job=state.jobs.find(j=>j.id===box.dataset.liveJob);if(job){box.innerHTML=jobContent(job);bindJobLinks(box);}});
}
window.renderConversationJobs=renderConversationJobs;
function trackJob(id){
 if(!state.chatJobs.has(id)){state.chatJobs.add(id);const box=message('job','正在读取任务进度…');box.dataset.liveJob=id;}
 renderConversationJobs();refreshJobs();
}
function setBusy(busy){
 state.busy=busy;
 for(const id of ['sendBtn','newConversation','conversationHistory','apiSettings','chatAttach','chatChooseFolder','chatChooseOutput','chatDirectory','chatRecursive','chatRecentProjects','chatOutputDir','uploadBtn'])$(id).disabled=busy||!!state.outdated;
 $('sendBtn').textContent=busy?'正在执行…':'发送并执行 ↑';$('conversationStatus').textContent=busy?'模型正在调用工具执行你的要求':'可以继续补充或修改要求';
}
function rememberConversation(id){
 state.session=id;
 local.set('fenjing.conversation',id||'');
 const url=new URL(location.href);
 url.searchParams.delete('new');
 if(id)url.searchParams.set('conversation',id);
 else{url.searchParams.delete('conversation');url.searchParams.set('new','1')}
 history.replaceState(null,'',url);
}
function displayConversationEvent(ev){
 if(ev.type==='user')message('user',ev.text);
 if(ev.type==='notice')message('notice',ev.text);
 if(ev.type==='tool')toolMessage(ev);
 if(ev.type==='tool_result'){
  let result;try{result=JSON.parse(ev.result)}catch{}
  message('tool',result?.message||result?.error||String(ev.result).slice(0,700));
  if(result?.dialogue_review){
   const details=document.createElement('details');details.className='message tool';
   const title=document.createElement('summary');title.textContent='台词本校正记录';details.append(title);
   for(const change of result.dialogue_review.changes){const row=document.createElement('p');row.textContent='第 '+(change.cue_index+1)+' 句：'+change.before+' → '+change.after+'（台词本第 '+change.script_line+' 行）';details.append(row);}
   if(result.dialogue_review.review_indices.length){const row=document.createElement('p');row.textContent='匹配不足待复核：第 '+result.dialogue_review.review_indices.map(index=>index+1).join('、')+' 句；识别原文已保留。';details.append(row);}
   $('chat').append(details);
  }
  if(result?.ok&&result.job_id)trackJob(result.job_id);
 }
 if(ev.type==='error')message('error','处理失败：'+ev.error);
 if(ev.type==='complete'){
  if(ev.reply)message('bot',ev.reply);
  if(ev.rendered&&ev.video_url){
   const box=message('bot','成片已导出，可以直接播放。');
   const video=document.createElement('video');video.controls=true;video.preload='metadata';video.src=ev.video_url;
   const link=document.createElement('a');link.href=ev.video_url;link.textContent='打开 / 下载成片';link.target='_blank';link.rel='noopener';
   box.append(video,link);scrollChat();
  }
 }
}
function renderConversation(record){
 conversationTitle=record.title;conversationUpdated=record.updated;state.connected=record.connected;
 state.chatJobs.clear();$('chat').replaceChildren(intro);
 record.messages.forEach(displayConversationEvent);
 if(record.busy)message('notice','这条会话正在另一窗口执行，完成后会更新。');
 if(record.interrupted)message('notice','上次执行中断，请在任务中心核对是否已创建任务。');
 renderConversationJobs();syncConversation();
}
async function openConversation(id){
 const record=await api('/api/conversations/'+id);
 let project=null;
 if(record.project_id){
  try{project=await api('/api/drama/projects/'+record.project_id);}
  catch{toast('旧素材目录暂不可用，可以重新选择目录');}
 }
 if(project){
  showProject(project);
  const available=new Set(project.episodes.filter(episode=>episode.ready).map(episode=>episode.episode));
  state.selected=new Set((record.options.selected_episodes||[]).filter(number=>available.has(number)));
  renderEpisodes();
 }else{
  state.project=null;state.selected.clear();
  $('directory').value='';$('recursive').checked=false;
  $('episodeCount').textContent='0';$('selectionCount').textContent='未选择';$('projectSummary').textContent='扫描后可检查集数与镜头顺序。';
  $('episodeList').replaceChildren();$('scanWarnings').hidden=true;$('selectAll').checked=false;$('selectAll').indeterminate=false;
  $('previewEpisode').innerHTML='<option value="">请先扫描</option>';
  $('newPreviewImage').hidden=true;$('newSubtitleOverlay').hidden=true;$('previewPlaceholder').hidden=false;
 }
 applyEditingOptions(record.options);
 state.refs=new Set(record.media_refs);await loadMedia();
 $('chatInput').value='';rememberConversation(id);renderConversation(record);
 watchConversation(record);
}
function watchConversation(record){
 clearTimeout(historyPoll);
 if(!record.busy)return;
 historyPoll=setTimeout(async()=>{
  if(state.session!==record.id||state.busy)return;
  try{
   const latest=await api('/api/conversations/'+record.id);
   if(state.session!==record.id||state.busy)return;
   if(!latest.busy||latest.updated!==conversationUpdated)renderConversation(latest);
   watchConversation(latest);
  }catch{if(state.session===record.id)watchConversation(record);}
 },1500);
}
async function initConversations(){
 const url=new URL(location.href);
 const id=url.searchParams.get('conversation')||(!url.searchParams.has('new')&&local.get('fenjing.conversation'));
 if(id){
  try{await openConversation(id)}catch(error){toast('无法打开上次会话：'+error.message)}
 }
}
$('conversationHistory').onclick=async()=>{
 if(state.busy)return;
 try{
  const data=await api('/api/conversations');
  const list=$('conversationList');list.replaceChildren();
  for(const item of data.conversations){
   const button=document.createElement('button');button.type='button';button.className='conversation-item';
   const title=document.createElement('strong');title.textContent=item.title;
   const date=document.createElement('span');date.textContent=(item.id===state.session?'当前 · ':'')+dateText(item.updated);
   button.append(title,date);
   button.onclick=async()=>{
    $('historyDialog').close();if(item.id===state.session)return;
    setBusy(true);
    try{await openConversation(item.id)}catch(error){toast(error.message)}finally{setBusy(false);}
   };
   list.append(button);
  }
  $('conversationEmpty').hidden=!!data.conversations.length;
  $('historyDialog').showModal();
 }catch(error){toast(error.message)}
};
$('closeConversationHistory').onclick=()=>$('historyDialog').close();
$('newWindow').onclick=()=>window.open('/?new=1','_blank','popup,noopener,width=1200,height=850');
$('newConversation').onclick=()=>{
 if(state.busy)return;
 clearTimeout(historyPoll);rememberConversation(null);state.connected=false;conversationTitle='';conversationUpdated=null;
 state.chatJobs.clear();state.refs.clear();loadMedia().catch(error=>toast(error.message));
 $('chat').replaceChildren(intro);$('chatInput').value='';
 renderConversationJobs();syncConversation();$('chatInput').focus();
};
async function send(){
 const text=$('chatInput').value.trim();if(!text||state.busy||state.outdated)return;
 setBusy(true);let pending,sent=false,needsConfig=false;
 try{
  if(state.session){
   const saved=await api('/api/conversations/'+state.session);
   if(saved.updated!==conversationUpdated)renderConversation(saved);
   state.connected=saved.connected;
   if(saved.busy){watchConversation(saved);toast('这条会话还有一轮正在执行');return;}
  }
  if(!state.config&&!state.connected){needsConfig=true;return;}
  const directory=$('chatDirectory').value.trim();
  if(directory&&(!state.project||state.project.directory.replaceAll('\\','/').replace(/\/$/,'').toLowerCase()!==directory.replaceAll('\\','/').replace(/\/$/,'').toLowerCase()||state.project.recursive!==$('chatRecursive').checked))await attachChatDirectory(false);
  if(!directory&&state.project){state.project=null;state.selected.clear();local.set('fenjing.project','');}
  $('outputDir').value=$('chatOutputDir').value.trim();const currentOptions={...options(),selected_episodes:selectedEpisodes()};savePrefs();
  if(!state.session||!state.connected||state.connectPending){
   const d=await api('/api/session',{base_url:$('baseUrl').value.trim(),api_key:$('apiKey').value.trim(),model:$('llmModel').value.trim(),project_id:state.project?.id||null,options:currentOptions,resume_id:state.session});
   rememberConversation(d.session_id);state.connected=true;state.connectPending=false;
  }
  message('user',text);$('chatInput').value='';sent=true;pending=message('notice','正在理解要求并安排剪辑…');
  const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session_id:state.session,text,media_refs:[...state.refs],project_id:state.project?.id||null,options:currentOptions})});
  if(!r.ok){const d=await r.json();throw Error(d.detail||'请求失败');}
  const reader=r.body.getReader(),decoder=new TextDecoder();let buffer='',completed=false;
  function receive(ev){
   pending?.remove();pending=null;
   displayConversationEvent(ev);
   if(ev.type==='tool')$('conversationStatus').textContent=toolLabels[ev.name]||'执行剪辑工具';
   if(ev.type==='error'||ev.type==='complete')completed=true;
   if(ev.type==='error'&&!$('chatInput').value)$('chatInput').value=text;
  }
  while(true){const {done,value}=await reader.read();buffer+=done?decoder.decode():decoder.decode(value,{stream:true});let n;while((n=buffer.indexOf('\n\n'))>=0){const block=buffer.slice(0,n);buffer=buffer.slice(n+2);const data=block.split('\n').filter(l=>l.startsWith('data: ')).map(l=>l.slice(6)).join('\n');if(data)receive(JSON.parse(data));}if(done)break;}
  if(!completed)throw Error('对话连接中断，请查看任务进度后再决定是否重试');
  const saved=await api('/api/conversations/'+state.session);
  conversationTitle=saved.title;conversationUpdated=saved.updated;
 }catch(e){pending?.remove();message('error','处理失败：'+e.message);if(sent&&!$('chatInput').value)$('chatInput').value=text;}
 finally{
  pending?.remove();setBusy(false);syncConversation();
  if(needsConfig){openConfig();toast('先配置你的对话 API，已输入的要求会保留');}
 }
}
$('sendBtn').onclick=send;$('chatInput').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send();}};
$('uploadBtn').onclick=()=>$('uploadFile').click();
$('uploadFile').onchange=async e=>{for(const f of e.target.files){try{const fd=new FormData();fd.append('file',f);const r=await fetch('/api/upload',{method:'POST',body:fd});const d=await r.json();if(!r.ok)throw Error(d.detail);state.refs.add(d.name);}catch(err){toast(err.message);}}e.target.value='';loadMedia();};
async function loadMedia(){const d=await api('/api/media');$('mediaRefs').innerHTML=d.files.map(name=>'<button data-ref="'+esc(name)+'" class="'+(state.refs.has(name)?'selected':'')+'">'+esc(name)+'</button>').join('');$('mediaRefs').querySelectorAll('button').forEach(b=>b.onclick=()=>{state.refs.has(b.dataset.ref)?state.refs.delete(b.dataset.ref):state.refs.add(b.dataset.ref);loadMedia();});}
