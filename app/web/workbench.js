 'use strict';
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const local={get(k){try{return localStorage.getItem(k)}catch{return null}},set(k,v){try{localStorage.setItem(k,v)}catch{}}};
const defaultStyle={font_size_ratio:.04,position_x_ratio:.5,position_y_ratio:.92,color:'#ffffff',outline:2,bold:true,font_name:'Microsoft YaHei',outline_color:'#000000',shadow:1};
const state={project:null,selected:new Set(),jobs:[],jobId:null,session:null,config:false,refs:new Set(),review:null,busy:false,poll:false,page:'chat',removed:null,newStyle:{...defaultStyle},detailKey:''};
const labels={queued:'排队中',running:'处理中',completed:'已完成',failed:'失败',partial:'部分完成',cancelled:'已停止',cancelling:'正在停止',interrupted:'上次中断',pending:'待处理'};
const stages={correcting:'台词本校正',queued:'等待处理',preparing:'准备镜头',recognizing:'识别台词',cached:'复用缓存',normalizing:'整理画面',joining:'拼接镜头',mixing:'处理声音',rendering:'导出成片',publishing:'保存成片'};
const isActive=j=>['running','queued','cancelling'].includes(j.status);
let toastTimer;
function toast(text){$('toast').textContent=text;$('toast').classList.add('visible');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').classList.remove('visible'),5500)}
async function fetchOK(url,body,method,signal){const r=await fetch(url,{method:method||(body===undefined?'GET':'POST'),headers:body===undefined?{}:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body),signal});if(!r.ok){let text=r.statusText;try{const d=await r.json();text=typeof d.detail==='string'?d.detail:JSON.stringify(d.detail||d)}catch{}throw Error(text)}return r}
async function api(url,body,method){return(await fetchOK(url,body,method)).json()}
function invalidateSession(){state.contextDirty=true;window.syncConversation?.()}
function options(){return{title:$('taskTitle').value.trim(),output_dir:$('outputDir').value.trim(),model:$('modelSelect').value||'small',language:$('language').value||null,subtitles:$('subtitles').checked,burn_subtitles:$('burn').checked,canvas:$('canvas').value,bgm_dir:$('bgmDir').value.trim(),bgm_ratio:Number($('ratio').value)/100,mood:$('mood').value,glossary:$('glossary').value.trim(),corrections:$('corrections').value.trim(),subtitle_style:{...state.newStyle},dialogue_book_id:$('dialogueBook').value,dialogue_correction:$('dialogueCorrection').checked}}
function savePrefs(){const opts=options();if(state.project)local.set('fenjing.words.'+state.project.directory,JSON.stringify({glossary:opts.glossary,corrections:opts.corrections,dialogue_book_id:opts.dialogue_book_id,dialogue_correction:opts.dialogue_correction}));delete opts.glossary;delete opts.corrections;if(state.project){delete opts.dialogue_book_id;delete opts.dialogue_correction;}local.set('fenjing.settings',JSON.stringify(opts))}
function showPage(name){if((name==='episodes'||name==='chat')&&state.outdated){toast('请先停止并重新启动服务，加载新版后台');return}state.page=name;$('conversationPanel').hidden=name!=='chat';$('jobsPanel').hidden=name!=='jobs';$('episodesPanel').hidden=name!=='episodes';$('taskPage').hidden=name!=='task';$('chatTab').classList.toggle('active',name==='chat');$('jobsTab').classList.toggle('active',name==='jobs'||name==='task');$('episodesTab').classList.toggle('active',name==='episodes');if(name==='episodes')scheduleNewPreview();if(name==='task')renderDetail();window.syncConversation?.();window.scrollTo({top:0,behavior:'instant'})}
function tab(name){showPage(name)}
$('jobsTab').onclick=$('backToJobs').onclick=()=>showPage('jobs');
$('chatTab').onclick=$('cancelNew').onclick=$('newTask').onclick=()=>showPage('chat');
$('episodesTab').onclick=()=>showPage('episodes');
for(const [button,field] of [['chooseFolder','directory'],['chooseOutput','outputDir'],['chooseBgm','bgmDir']])$(button).onclick=async()=>{const b=$(button);b.disabled=true;try{const r=await api('/api/drama/choose-folder',{});if(r.directory){$(field).value=r.directory;invalidateSession();savePrefs()}}catch(e){toast(e.message)}finally{b.disabled=false}};
for(const id of ['modelSelect','language','subtitles','burn','canvas','bgmDir','ratio','mood','glossary','corrections','outputDir','taskTitle'])$(id).addEventListener('change',()=>{invalidateSession();savePrefs();if(id==='canvas')scheduleNewPreview(true);if(id==='modelSelect')modelHint()});
$('ratio').oninput=()=>$('ratioLabel').textContent=$('ratio').value+'%';
function modelHint(){$('modelHint').textContent=$('modelSelect').value==='large-v3-turbo'?'增强模型 · 更适合正式识别；本机 CPU 处理需要更多时间。':$('modelSelect').value==='tiny'?'快速试跑 · 适合检查流程，正式台词建议使用增强模型。':'标准模型 · 速度与准确度折中，可结合人名术语提示。'}
async function recentProjects(){const d=await api('/api/drama/projects');$('recentProjects').innerHTML='<option value="">最近使用的目录</option>'+d.projects.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.directory)+'</option>').join('');window.syncConversation?.()}
function selectedEpisodes(){return [...state.selected].sort((a,b)=>a-b)}
function episodeSelectionKey(project){return 'fenjing.selectedEpisodes.'+project.directory}
function readEpisodeSelection(project){
 let saved=[];
 try{saved=JSON.parse(local.get(episodeSelectionKey(project))||'[]')}catch{}
 const ready=new Set(project.episodes.filter(e=>e.ready).map(e=>e.episode));
 return new Set(Array.isArray(saved)?saved.filter(n=>ready.has(n)):[]);
}
function saveEpisodeSelection(){
 local.set(episodeSelectionKey(state.project),JSON.stringify(selectedEpisodes()));
 renderEpisodes();invalidateSession();
}
function showProject(p){let words={};try{words=JSON.parse(local.get('fenjing.words.'+p.directory)||JSON.stringify(p.subtitle_vocabulary||{}))}catch{}$('glossary').value=words.glossary||'';$('corrections').value=words.corrections||'';$('dialogueBook').value=words.dialogue_book_id||'';$('dialogueCorrection').checked=words.dialogue_correction!==false;showDialogueBook().catch(error=>toast(error.message));state.project=p;state.selected=readEpisodeSelection(p);invalidateSession();$('directory').value=p.directory;$('recursive').checked=p.recursive;$('episodeCount').textContent=p.episodes.length;$('projectSummary').textContent=p.episodes.length+' 集 · '+p.total_clips+' 个镜头 · '+p.directory;const warnings=[];if(p.unmatched.length)warnings.push('未识别命名：'+p.unmatched.slice(0,20).join('、'));const conflicts=p.episodes.filter(e=>!e.ready);if(conflicts.length)warnings.push('第 '+conflicts.map(e=>e.episode).join('、')+' 集有重复镜头号。');if(p.skipped.length)warnings.push(p.skipped.length+' 个目录外链接已跳过。');$('scanWarnings').hidden=!warnings.length;$('scanWarnings').textContent=warnings.join('\n');local.set('fenjing.directory',p.directory);local.set('fenjing.project',p.id);$('previewEpisode').innerHTML=p.episodes.map(e=>'<option value="'+e.episode+'">第 '+e.episode+' 集</option>').join('');renderEpisodes();scheduleNewPreview(true);window.syncConversation?.()}
$('scanBtn').onclick=async()=>{const b=$('scanBtn');b.disabled=true;b.textContent='正在扫描…';try{showProject(await api('/api/drama/projects',{directory:$('directory').value.trim(),recursive:$('recursive').checked}));$('episodeDetails').open=false;await recentProjects();toast('已整理好素材，请检查集数与输出设置')}catch(e){toast(e.message)}finally{b.disabled=false;b.textContent='扫描并分集'}};
$('recentProjects').onchange=async e=>{if(!e.target.value)return;try{showProject(await api('/api/drama/projects/'+e.target.value));$('episodeDetails').open=false}catch(err){toast(err.message)}};
function renderEpisodes(){const p=state.project;if(!p)return;$('episodeList').innerHTML=p.episodes.length?p.episodes.map(e=>'<article class="episode-card '+(state.selected.has(e.episode)?'selected':'')+'"><div class="card-title"><label class="check"><input type="checkbox" data-episode="'+e.episode+'" '+(state.selected.has(e.episode)?'checked':'')+' '+(!e.ready?'disabled':'')+'> 第 '+e.episode+' 集</label><span class="card-number">'+String(e.episode).padStart(2,'0')+'</span></div><span class="hint">'+e.count+' 个镜头 · '+(e.ready?'可处理':'命名冲突')+'</span><div class="shots">'+e.clips.slice(0,3).map(c=>'<div class="shot"><span>'+String(c.shot).padStart(2,'0')+'</span><span title="'+esc(c.name)+'">'+esc(c.name)+'</span></div>').join('')+(e.clips.length>3?'<div class="hint">还有 '+(e.clips.length-3)+' 个镜头</div>':'')+'</div></article>').join(''):'<p class="hint">没有找到可分集素材，请检查命名或开启包含子文件夹。</p>';$('episodeList').querySelectorAll('[data-episode]').forEach(el=>el.onchange=()=>{const n=Number(el.dataset.episode);el.checked?state.selected.add(n):state.selected.delete(n);saveEpisodeSelection()});$('selectionCount').textContent='已选 '+state.selected.size+' 集';const count=p.episodes.filter(e=>e.ready).length;$('selectAll').checked=count>0&&state.selected.size===count;$('selectAll').indeterminate=state.selected.size>0&&state.selected.size<count}
$('selectAll').onchange=()=>{
 if(!state.project)return;
 state.selected=new Set($('selectAll').checked?state.project.episodes.filter(e=>e.ready).map(e=>e.episode):[]);
 saveEpisodeSelection();
};
const dateText=t=>new Date(t*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
const jobTitle=j=>j.title||j.directory.split(/[\\/]/).filter(Boolean).pop()||'剪辑任务';
function progressOf(j){const done=j.episodes.filter(e=>e.status==='completed'&&!e.needs_render).length;let current=0;if(j.status==='running'){const p=j.progress||{},n=Math.max(1,p.clips||1),clip=Math.max(1,p.clip||1),ratio=Math.min(1,Math.max(0,(p.seconds||0)/(p.total_seconds||1)));current=['correcting','joining','mixing','rendering','publishing'].includes(p.stage)?({correcting:.71,joining:.72,mixing:.78,rendering:.85,publishing:.97}[p.stage]):.7*(clip-1+(p.stage==='normalizing'?.9:p.stage==='recognizing'?.15+.65*ratio:.05))/n}return Math.min(100,Math.round((done+current)/Math.max(1,j.episodes.length)*100))}
async function refreshJobs(){if(state.poll)return;state.poll=true;try{const d=await api('/api/drama/jobs');state.jobs=d.jobs;$('jobCount').textContent=d.jobs.length;renderJobs();if(state.page==='task')renderDetail();window.renderConversationJobs?.()}catch(e){toast(e.message)}finally{state.poll=false}}
$('refreshJobs').onclick=refreshJobs;$('jobFilter').onchange=$('jobSearch').oninput=renderJobs;
function renderJobs(){const jobs=state.jobs,active=jobs.filter(isActive).length,done=jobs.filter(j=>j.status==='completed').length;$('jobStats').innerHTML=[[active,'正在进行'],[done,'已完成任务'],[jobs.filter(j=>!isActive(j)&&j.status!=='completed').length,'待处理任务'],[jobs.reduce((n,j)=>n+j.episodes.filter(e=>e.status==='completed').length,0),'已完成集数']].map(([n,t])=>'<div class="stat"><strong>'+String(n).padStart(2,'0')+'</strong><span>'+t+'</span></div>').join('');const query=$('jobSearch').value.trim().toLowerCase(),filter=$('jobFilter').value;const visible=jobs.filter(j=>(jobTitle(j)+' '+j.directory).toLowerCase().includes(query)&&(filter==='all'||filter==='active'&&isActive(j)||filter==='completed'&&j.status==='completed'||filter==='attention'&&!isActive(j)&&j.status!=='completed'));
$('jobList').innerHTML=visible.length?visible.map(j=>{const done=j.episodes.filter(e=>e.status==='completed').length;return '<article class="job-card" data-job="'+j.id+'"><button class="job-open" data-open="'+j.id+'"><div class="job-card-top"><span class="job-symbol">▤</span><span class="status '+esc(j.status)+'">'+esc(labels[j.status]||j.status)+'</span></div><h3>'+esc(jobTitle(j))+'</h3><div class="job-subtitle">'+j.episodes.length+' 集 · '+esc(j.options.model||'small')+' · '+esc(j.current_episode&&isActive(j)?'正在处理第 '+j.current_episode+' 集':done+' 集已完成')+'</div><div class="progress"><i style="width:'+progressOf(j)+'%"></i></div><div class="job-card-bottom"><span>'+dateText(j.created)+'</span><span style="margin-right:36px">查看任务 →</span></div></button>'+(!isActive(j)?'<button class="job-delete" data-delete="'+j.id+'" title="移出列表，保留成片">删除</button>':'')+'</article>'}).join(''):'<div class="empty"><div class="empty-symbol">▥</div><h2>'+(jobs.length?'没有符合条件的任务':'从一个故事开始')+'</h2><p>'+(jobs.length?'试试其他筛选条件。':'选好素材目录，我们来整理镜头、识别字幕。')+'</p>'+(!jobs.length?'<button class="primary" id="emptyCreate">去对话剪辑 →</button>':'')+'</div>';
$('jobList').querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>{state.jobId=b.dataset.open;state.detailKey='';showPage('task')});$('jobList').querySelectorAll('[data-delete]').forEach(b=>b.onclick=()=>removeJob(b.dataset.delete));if($('emptyCreate'))$('emptyCreate').onclick=()=>showPage('chat')}
async function removeJob(id){if(state.outdated){toast('请先重新启动服务，再使用任务删除');return}try{await api('/api/drama/jobs/'+id,undefined,'DELETE');state.removed=id;$('undoDelete').hidden=false;if(state.jobId===id){state.jobId=null;showPage('jobs')}await refreshJobs();toast('已移出任务列表，成片保留')}catch(e){toast(e.message)}}
$('restoreJob').onclick=async()=>{if(!state.removed)return;try{await api('/api/drama/jobs/'+state.removed+'/restore',{});state.removed=null;$('undoDelete').hidden=true;await refreshJobs()}catch(e){toast(e.message)}};
function renderDetail(){const j=state.jobs.find(j=>j.id===state.jobId);if(!j){$('jobDetail').innerHTML='<div class="glass empty"><h2>任务不在当前列表中</h2><p>可返回任务中心选择其他任务。</p></div>';return}const key=JSON.stringify(j);if(key===state.detailKey)return;state.detailKey=key;const p=j.progress||{},done=j.episodes.filter(e=>e.status==='completed').length,active=isActive(j),stage=active?(stages[p.stage]||labels[j.status]):labels[j.status];
$('jobDetail').innerHTML='<div class="detail-heading"><div><div class="eyebrow">TASK / '+j.id.slice(0,8).toUpperCase()+'</div><h1>'+esc(jobTitle(j))+'</h1><p class="muted">'+dateText(j.created)+' 创建 · '+j.episodes.length+' 集</p></div><div class="detail-actions"><button id="jobAction" class="'+(active?'secondary':'primary')+'" '+(j.status==='cancelling'?'disabled':'')+'>'+(active?'停止任务':'继续 / 重试未完成集')+'</button>'+(!active?'<button id="deleteDetail" class="subtle danger">删除任务</button>':'')+'</div></div><div class="detail-layout"><div class="detail-main"><section class="glass detail-panel"><div class="live-heading"><div><span class="hint">'+(active?'当前工作状态':'任务状态')+'</span><h2>'+esc(stage)+'</h2></div><strong>'+progressOf(j)+'%</strong></div><div class="progress"><i style="width:'+progressOf(j)+'%"></i></div><div class="progress-caption"><span>'+esc(j.current_episode&&active?'第 '+j.current_episode+' 集 · ':'')+esc(j.message)+'</span><span>'+done+'/'+j.episodes.length+' 集</span></div>'+(active?'<div class="steps">'+['preparing','recognizing','normalizing','joining','rendering'].map(s=>'<span class="stage-pill '+(p.stage===s?'current':'')+'">'+stages[s]+'</span>').join('')+'</div><p class="hint">'+(p.clip?'当前镜头 '+p.clip+' / '+p.clips+' · ':'')+esc(p.clip_name||'')+(p.total_seconds?' · 已识别 '+Number(p.seconds||0).toFixed(1)+' / '+Number(p.total_seconds).toFixed(1)+' 秒':'')+'</p><p class="hint">百分比按处理阶段估算。</p>':'')+'</section><section class="glass detail-panel"><h2>本次成片</h2>'+j.episodes.map(e=>{const root='/api/drama/jobs/'+j.id+'/episodes/'+e.episode;return '<div class="result-row"><div class="card-title"><strong>第 '+e.episode+' 集</strong><span class="status '+esc(e.status)+'">'+esc(labels[e.status]||e.status)+(e.needs_render?' · 待重新导出':'')+'</span></div>'+(e.error?'<p class="error">'+esc(e.error)+'</p>':'')+(e.result?'<p class="hint">'+(e.result.duration_us/1e6).toFixed(1)+' 秒 · '+e.result.width+' × '+e.result.height+' · '+e.result.subtitle_count+' 条字幕'+(e.result.low_confidence_count?' · '+e.result.low_confidence_count+' 条建议复核':'')+'</p><div class="result-links"><button data-review="'+e.episode+'" '+(active?'disabled':'')+'>预览 / 调整字幕</button><a href="'+root+'/file/video" target="_blank" rel="noopener">播放成片 ↗</a><a href="'+root+'/file/srt">SRT</a><a href="'+root+'/file/ass">ASS</a><a href="'+root+'/file/timeline">时间线</a></div><p class="path-text">'+esc(e.result.video)+'</p>':'<p class="hint">'+e.clips.length+' 个镜头 · '+(e.status==='running'?'正在处理':'等待生成成片')+'</p>')+'</div>'}).join('')+'</section></div><aside class="detail-side"><section class="glass detail-panel"><h2>任务信息</h2><div class="info-line"><span>素材目录</span><strong>'+esc(j.directory)+'</strong></div><div class="info-line"><span>输出目录</span><strong>'+esc(j.output_dir||'工作台任务目录')+'</strong></div><div class="info-line"><span>字幕识别</span><strong>'+esc(j.options.subtitles?j.options.model+' · 本机识别':'未开启')+'</strong></div><div class="info-line"><span>人名与术语</span><strong>'+esc(j.options.glossary||'未设置')+'</strong></div></section><section class="glass detail-panel"><h2>工作记录</h2><ol class="events">'+(j.events?.length?j.events.slice(-20).reverse().map(e=>'<li><time>'+new Date(e.time*1000).toLocaleTimeString('zh-CN')+'</time>'+esc((e.episode?'第 '+e.episode+' 集 · ':'')+e.message)+'</li>').join(''):'<li>任务创建于 '+dateText(j.created)+'<br>'+esc(j.message)+'</li>')+'</ol></section></aside></div>';
$('jobAction').onclick=async()=>{try{await api('/api/drama/jobs/'+j.id+'/'+(active?'cancel':'resume'),{});await refreshJobs()}catch(e){toast(e.message)}};if($('deleteDetail'))$('deleteDetail').onclick=()=>removeJob(j.id);$('jobDetail').querySelectorAll('[data-review]').forEach(b=>b.onclick=()=>openReview(j.id,Number(b.dataset.review)))}
function overlay(el,stage,style,text,height){text=cleanSubtitleText(text);el.hidden=!text;el.textContent=text;const scale=stage.clientHeight/height;el.style.fontSize=Math.max(1,Math.floor(height*style.font_size_ratio))*scale+'px';el.style.left=style.position_x_ratio*100+'%';el.style.top=style.position_y_ratio*100+'%';el.style.color=style.color;el.style.fontFamily='\"'+style.font_name+'\", \"Microsoft YaHei\", sans-serif';el.style.textShadow=(style.shadow*scale)+'px '+(style.shadow*scale)+'px 0 #0008';el.style.fontWeight=String(subtitleFontWeight(style));el.style.webkitTextStroke=(style.outline*scale)+'px '+style.outline_color;el.style.paintOrder='stroke fill'}
function setupDrag(overlayId,stageId,getStyle,prefix,changed){const el=$(overlayId),stage=$(stageId);let dragging=false;el.onpointerdown=e=>{dragging=true;el.setPointerCapture(e.pointerId);e.preventDefault()};el.onpointermove=e=>{if(!dragging)return;const r=stage.getBoundingClientRect(),s=getStyle();s.position_x_ratio=Math.min(.95,Math.max(.05,(e.clientX-r.left)/r.width));s.position_y_ratio=Math.min(.98,Math.max(.08,(e.clientY-r.top)/r.height));syncStyleControls(prefix,s);changed()};el.onpointerup=el.onpointercancel=()=>{dragging=false;changed()}}
const newPreview={timer:null,controller:null,seq:0,cleanUrl:null,exactUrl:null,key:'',height:1080};
function newStyleChanged(){invalidateSession();savePrefs();if(newPreview.cleanUrl){$('newPreviewImage').src=newPreview.cleanUrl;overlay($('newSubtitleOverlay'),$('newPreviewStage'),state.newStyle,$('previewText').value,newPreview.height)}scheduleNewPreview()}
function scheduleNewPreview(reset=false){if(reset)newPreview.key='';clearTimeout(newPreview.timer);newPreview.controller?.abort();newPreview.seq++;if(!state.project||state.page!=='episodes'||!$('previewEpisode').value)return;$('newPreviewStatus').textContent='正在更新字幕预览…';newPreview.timer=setTimeout(updateNewPreview,400)}
async function imageFrom(url,body,signal){return URL.createObjectURL(await(await fetchOK(url,body,'POST',signal)).blob())}
function setStage(stage,width,height,maxHeight){stage.style.aspectRatio=width+'/'+height;stage.style.width='min(100%, '+Math.round(maxHeight*width/height)+'px)'}
async function updateNewPreview(){const seq=newPreview.seq,controller=new AbortController();newPreview.controller=controller;const ep=Number($('previewEpisode').value),canvas=$('canvas').value,key=state.project.id+':'+ep+':'+canvas,url='/api/drama/projects/'+state.project.id+'/preview-frame';$('newPreviewStatus').textContent='正在生成与导出一致的字幕预览…';try{if(newPreview.key!==key||!newPreview.cleanUrl){const clean=await imageFrom(url,{episode:ep,time_us:0,text:'',canvas},controller.signal);if(seq!==newPreview.seq){URL.revokeObjectURL(clean);return}if(newPreview.cleanUrl)URL.revokeObjectURL(newPreview.cleanUrl);newPreview.cleanUrl=clean;newPreview.key=key;const img=new Image();img.src=clean;await img.decode();setStage($('newPreviewStage'),img.naturalWidth,img.naturalHeight,340);newPreview.height=canvas==='9:16'?1920:canvas==='16:9'||canvas==='1:1'?1080:img.naturalHeight;$('newPreviewImage').src=clean;$('newPreviewImage').hidden=false;$('previewPlaceholder').hidden=true}const exact=await imageFrom(url,{episode:ep,time_us:0,text:$('previewText').value,style:state.newStyle,canvas},controller.signal);if(seq!==newPreview.seq){URL.revokeObjectURL(exact);return}if(newPreview.exactUrl)URL.revokeObjectURL(newPreview.exactUrl);newPreview.exactUrl=exact;$('newPreviewImage').src=exact;const drag=$('newSubtitleOverlay');overlay(drag,$('newPreviewStage'),state.newStyle,$('previewText').value,newPreview.height);drag.style.opacity='0';$('newPreviewStatus').textContent='精确预览 · 字幕可拖动，字号与位置会用于导出。'}catch(e){if(e.name!=='AbortError')$('newPreviewStatus').textContent='预览未完成：'+e.message}}
$('previewText').oninput=()=>{ $('newSubtitleOverlay').style.opacity='1';newStyleChanged()};$('previewEpisode').onchange=()=>scheduleNewPreview(true);
setupDrag('newSubtitleOverlay','newPreviewStage',()=>state.newStyle,'new',()=>{$('newSubtitleOverlay').style.opacity='1';newStyleChanged()});
function readCues(){return [...$('cueList').querySelectorAll('.cue')].map(row=>({start_us:Math.round(Number(row.querySelector('.start').value)*1e6),end_us:Math.round(Number(row.querySelector('.end').value)*1e6),text:row.querySelector('.text').value.trim(),confidence:state.review.data.cues[Number(row.dataset.cue)]?.confidence??null}))}
async function openReview(jid,episode){if(state.outdated){toast('请先重新启动服务，再使用字幕预览');return}try{const data=await api('/api/drama/jobs/'+jid+'/episodes/'+episode+'/subtitles');state.review={jid,episode,data,style:{...defaultStyle,...data.subtitle_style},dirty:false};$('subtitleTitle').textContent='第 '+episode+' 集 · 字幕与样式';$('reviewStatus').textContent='';$('onlyLowConfidence').checked=false;setStage($('reviewStage'),data.width,data.height,340);$('reviewVideo').src='/api/drama/jobs/'+jid+'/episodes/'+episode+'/preview-video';$('reviewFrame').hidden=true;$('reviewMeta').textContent=data.width+' × '+data.height+' · '+(data.duration_us/1e6).toFixed(1)+' 秒 · '+data.video_track.length+' 个镜头';styleControls('reviewStyleControls','review',state.review.style,reviewChanged);renderCues();renderDialogueReview();$('subtitleDialog').showModal()}catch(e){toast(e.message)}}
function renderCues(){$('cueList').innerHTML=state.review.data.cues.map((c,i)=>'<div class="cue '+((c.confidence!==null&&c.confidence<.65)||dialogueNeedsReview(c)?'low':'')+'" data-cue="'+i+'"><input aria-label="第'+(i+1)+'句开始时间" class="start" type="number" min="0" step=".01" value="'+(c.start_us/1e6).toFixed(3)+'"><input aria-label="第'+(i+1)+'句结束时间" class="end" type="number" min="0" step=".01" value="'+(c.end_us/1e6).toFixed(3)+'"><textarea aria-label="第'+(i+1)+'句台词" class="text" rows="1">'+esc(c.text)+'</textarea><button class="seek" title="定位试听">▶</button><button class="delete" title="删除本句">×</button></div>').join('');$('cueList').querySelectorAll('.cue').forEach(row=>{row.querySelector('.seek').onclick=()=>{$('reviewVideo').currentTime=Number(row.querySelector('.start').value)+.01;$('reviewVideo').play().catch(()=>{})};row.querySelector('.delete').onclick=()=>{state.review.data.cues=readCues();state.review.data.cues.splice(Number(row.dataset.cue),1);renderCues();reviewChanged()};row.querySelectorAll('input,textarea').forEach(el=>el.oninput=reviewChanged)});filterCues()}
function filterCues(){$('cueList').querySelectorAll('.cue').forEach(row=>row.hidden=$('onlyLowConfidence').checked&&!row.classList.contains('low'))}
$('onlyLowConfidence').onchange=filterCues;
$('addCue').onclick=()=>{const r=state.review;r.data.cues=readCues();const last=r.data.cues.at(-1)?.end_us||0;if(last>=r.data.duration_us){toast('末句已到视频结尾，请先调整时间');return}r.data.cues.push({start_us:last,end_us:Math.min(last+1000000,r.data.duration_us),text:'新字幕',confidence:null});$('onlyLowConfidence').checked=false;renderCues();reviewChanged();$('cueList').scrollTop=$('cueList').scrollHeight};
const reviewPreview={timer:null,controller:null,seq:0,url:null};
function activeText(){if(!state.review)return '';const t=$('reviewVideo').currentTime*1e6;return readCues().find(c=>t>=c.start_us&&t<c.end_us)?.text||''}
function refreshReviewOverlay(){if(!state.review)return;overlay($('reviewOverlay'),$('reviewStage'),state.review.style,activeText(),state.review.data.height)}
function reviewChanged(){if(!state.review)return;state.review.dirty=true;$('reviewStatus').textContent='有未保存的修改';$('reviewFrame').hidden=true;$('reviewOverlay').style.opacity='1';refreshReviewOverlay();scheduleReviewFrame()}
function scheduleReviewFrame(){clearTimeout(reviewPreview.timer);reviewPreview.controller?.abort();reviewPreview.seq++;if(!state.review||!$('subtitleDialog').open||!$('reviewVideo').paused)return;$('reviewPreviewStatus').textContent='正在更新字幕预览…';reviewPreview.timer=setTimeout(updateReviewFrame,300)}
async function updateReviewFrame(){const seq=reviewPreview.seq,r=state.review;if(!r)return;const controller=new AbortController();reviewPreview.controller=controller;$('reviewPreviewStatus').textContent='正在生成精确预览…';try{const url=await imageFrom('/api/drama/jobs/'+r.jid+'/episodes/'+r.episode+'/preview-frame',{time_us:Math.min(r.data.duration_us-1,Math.round($('reviewVideo').currentTime*1e6)),text:activeText(),style:r.style},controller.signal);if(seq!==reviewPreview.seq||!$('reviewVideo').paused){URL.revokeObjectURL(url);return}if(reviewPreview.url)URL.revokeObjectURL(reviewPreview.url);reviewPreview.url=url;$('reviewFrame').src=url;$('reviewFrame').hidden=false;refreshReviewOverlay();$('reviewOverlay').style.opacity='0';$('reviewPreviewStatus').textContent='精确预览 · 与导出使用同一字幕渲染器。'}catch(e){if(e.name!=='AbortError')$('reviewPreviewStatus').textContent='预览未完成：'+e.message}}
$('reviewVideo').onloadedmetadata=()=>{const first=state.review?.data.cues[0];if(first)$('reviewVideo').currentTime=(first.start_us+Math.min(100000,(first.end_us-first.start_us)/2))/1e6;scheduleReviewFrame()};
$('reviewVideo').onplay=()=>{clearTimeout(reviewPreview.timer);reviewPreview.controller?.abort();reviewPreview.seq++;$('reviewFrame').hidden=true;$('reviewOverlay').style.opacity='1';refreshReviewOverlay();$('reviewPreviewStatus').textContent='播放中 · 字幕位置实时示意，暂停查看精确效果。'};
$('reviewVideo').onpause=$('reviewVideo').onseeked=scheduleReviewFrame;
$('reviewPlay').onclick=()=>{$('reviewVideo').paused?$('reviewVideo').play().catch(e=>toast(e.message)):$('reviewVideo').pause()};
$('reviewSeek').oninput=()=>{$('reviewFrame').hidden=true;$('reviewOverlay').style.opacity='1';$('reviewVideo').currentTime=Number($('reviewSeek').value);refreshReviewOverlay()};
function playbackControls(){const v=$('reviewVideo');const stamp=t=>Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');$('reviewSeek').max=Number.isFinite(v.duration)?v.duration:1;$('reviewSeek').value=v.currentTime;$('reviewPlay').textContent=v.paused?'▶ 播放':'Ⅱ 暂停';$('reviewTime').textContent=stamp(v.currentTime)+' / '+stamp(Number.isFinite(v.duration)?v.duration:0)}
for(const event of ['loadedmetadata','timeupdate','play','pause'])$('reviewVideo').addEventListener(event,playbackControls);
$('reviewVideo').ontimeupdate=()=>{const t=$('reviewVideo').currentTime;$('cueList').querySelectorAll('.cue').forEach(row=>row.classList.toggle('playing',t>=Number(row.querySelector('.start').value)&&t<Number(row.querySelector('.end').value)));if($('reviewFrame').hidden)refreshReviewOverlay()};
setupDrag('reviewOverlay','reviewStage',()=>state.review.style,'review',reviewChanged);
$('reviewStage').ondblclick=()=>{$('reviewVideo').paused?$('reviewVideo').play().catch(()=>{}):$('reviewVideo').pause()};
async function saveCues(render){$('saveCues').disabled=$('saveAndRender').disabled=true;try{const r=state.review,root='/api/drama/jobs/'+r.jid+'/episodes/'+r.episode;const data=await api(root+'/subtitles',{cues:readCues(),style:r.style},'PUT');r.data=data;r.dirty=false;if(render){await api(root+'/render',{});$('subtitleDialog').close();state.jobId=r.jid;state.detailKey='';showPage('task');toast('修改已保存，正在重新导出')}else{$('reviewStatus').textContent='已保存；重新导出后才会更新成片';toast('字幕与样式已保存')}await refreshJobs()}catch(e){toast(e.message)}finally{$('saveCues').disabled=$('saveAndRender').disabled=false}}
$('saveCues').onclick=()=>saveCues(false);$('saveAndRender').onclick=()=>saveCues(true);
function closeReview(){if(state.review?.dirty&&!confirm('有未保存的字幕或样式修改，确定放弃并关闭吗？'))return;$('subtitleDialog').close()}
$('closeSubtitle').onclick=closeReview;$('subtitleDialog').addEventListener('cancel',e=>{e.preventDefault();closeReview()});$('subtitleDialog').addEventListener('close',()=>{$('reviewVideo').pause();clearTimeout(reviewPreview.timer);reviewPreview.controller?.abort();reviewPreview.seq++;if(reviewPreview.url)URL.revokeObjectURL(reviewPreview.url);reviewPreview.url=null;state.review=null});
new ResizeObserver(()=>{if(state.review&&$('reviewFrame').hidden)refreshReviewOverlay()}).observe($('reviewStage'));
let dialogueBooks=[];
async function loadDialogueBooks(selected){
 const data=await api('/api/drama/dialogue-books');dialogueBooks=data.books;
 const previous=selected??$('dialogueBook').value;
 $('dialogueBook').innerHTML='<option value="">不使用台词本</option>'+dialogueBooks.map(book=>'<option value="'+book.id+'">'+esc(book.name)+'</option>').join('');
 $('dialogueBook').value=dialogueBooks.some(book=>book.id===previous)?previous:'';
 if(previous&&!$('dialogueBook').value)toast('上次选择的台词本不存在，请重新导入');
 await showDialogueBook();
}
async function showDialogueBook(){
 const id=$('dialogueBook').value,book=dialogueBooks.find(item=>item.id===id);
 $('dialogueBookPreview').hidden=!book;
 if(!book){$('dialogueBookSummary').textContent='支持“人物：台词”、“[人物] 台词”或纯台词，集数标题可选；未分集的台词本一次用于一集。';return;}
 $('dialogueBookSummary').textContent=(book.single_episode?'未分集 · 单集使用':book.episode_count+' 集')+' · '+book.line_count+' 条发言 · '+book.encoding+' · '+book.name;
 $('dialoguePreviewEpisode').innerHTML=book.single_episode?'<option value="">单集台词</option>':book.episodes.map(number=>'<option value="'+number+'">第 '+number+' 集</option>').join('');
 if(book.episodes.includes(Number($('previewEpisode').value)))$('dialoguePreviewEpisode').value=$('previewEpisode').value;
 await previewDialogueBook();
}
async function previewDialogueBook(){
 const id=$('dialogueBook').value,episode=$('dialoguePreviewEpisode').value;
 if(!id)return;
 try{const book=await api('/api/drama/dialogue-books/'+id+(episode?'?episode='+episode:''));
 if(id!==$('dialogueBook').value)return;
 $('dialoguePreviewText').textContent=book.preview.map(row=>(row.speaker?row.speaker+'：':'')+row.text).join('\n')+(book.preview_total>10?'\n…仅预览前 10 条':'');
 }catch(error){toast(error.message)}
}
function renderDialogueReview(){
 const review=state.review?.data.dialogue_review,box=$('dialogueReview');
 box.hidden=!review;if(!review)return;
 box.replaceChildren();const title=document.createElement('summary');title.textContent=review.message;box.append(title);
 const note=document.createElement('p');note.className='hint';note.textContent='以下为自动校正记录。原识别文字保留在本机；请试听复核，手动修改不会再次被台词本覆盖。';box.append(note);
 for(const change of review.changes){const row=document.createElement('p');row.className='hint';row.textContent='第 '+(change.cue_index+1)+' 句：'+change.before+' → '+change.after+'（'+(change.speaker||'台词')+'，台词本第 '+change.script_line+' 行）';box.append(row);}
 if(review.review_indices.length){const row=document.createElement('p');row.className='hint';row.textContent='匹配不足待复核：第 '+review.review_indices.map(index=>index+1).join('、')+' 句。';box.append(row);}
}
function dialogueNeedsReview(cue){const data=state.review?.data;return !!data?.dialogue_review?.review_indices.some(index=>{const original=data.original_cues?.[index];return original?.start_us===cue.start_us&&original?.end_us===cue.end_us;});}
$('dialogueBook').onchange=()=>{showDialogueBook().catch(error=>toast(error.message));invalidateSession();savePrefs()};
$('dialogueCorrection').onchange=()=>{invalidateSession();savePrefs()};
$('dialoguePreviewEpisode').onchange=previewDialogueBook;
$('importDialogueBook').onclick=()=>$('dialogueBookFile').click();
$('dialogueBookFile').onchange=async()=>{
 const file=$('dialogueBookFile').files[0];if(!file)return;
 const button=$('importDialogueBook');button.disabled=true;
 try{
  const form=new FormData();form.append('file',file);
  const response=await fetch('/api/drama/dialogue-books/import',{method:'POST',body:form});
  const data=await response.json();if(!response.ok)throw Error(data.detail||'台词本导入失败');
  await loadDialogueBooks(data.id);$('dialogueCorrection').checked=true;$('dialogueBookPreview').open=true;
  invalidateSession();savePrefs();toast('台词本已导入，请检查解析预览；之后通过对话创建剪辑任务');
 }catch(error){toast(error.message)}finally{button.disabled=false;$('dialogueBookFile').value='';}
};
function applyEditingOptions(prefs){
 for(const [id,key] of [['outputDir','output_dir'],['taskTitle','title'],['glossary','glossary'],['corrections','corrections'],['canvas','canvas'],['language','language'],['bgmDir','bgm_dir'],['mood','mood']]){
  if(prefs[key]!==undefined)$(id).value=prefs[key]??'';
 }
 if([...$('modelSelect').options].some(option=>option.value===prefs.model))$('modelSelect').value=prefs.model;
 if(prefs.subtitle_style)state.newStyle={...defaultStyle,...prefs.subtitle_style};
 if(prefs.dialogue_book_id!==undefined){$('dialogueBook').value=prefs.dialogue_book_id;showDialogueBook().catch(error=>toast(error.message));}
 if(prefs.dialogue_correction!==undefined)$('dialogueCorrection').checked=prefs.dialogue_correction;
 if(prefs.bgm_ratio!==undefined)$('ratio').value=prefs.bgm_ratio*100;
 for(const [id,key] of [['subtitles','subtitles'],['burn','burn_subtitles']])if(prefs[key]!==undefined)$(id).checked=prefs[key];
 $('ratioLabel').textContent=$('ratio').value+'%';
 modelHint();
 styleControls('newStyleControls','new',state.newStyle,()=>{$('newSubtitleOverlay').style.opacity='1';newStyleChanged()});
}
async function init(){
$('directory').value=local.get('fenjing.directory')||'';$('baseUrl').value=local.get('fenjing.baseUrl')||$('baseUrl').value;$('llmModel').value=local.get('fenjing.model')||$('llmModel').value;
let prefs={};try{prefs=JSON.parse(local.get('fenjing.settings')||'{}')}catch{}
applyEditingOptions(prefs);
try{
 const d=await api('/api/drama/models');
 if(d.ui_version!==8){
  state.outdated=true;$('serviceNotice').hidden=false;
  $('serviceNotice').textContent='新版界面已加载，但后台仍是旧版。请双击“停止AI剪辑.bat”，再运行“启动AI剪辑.bat”，然后刷新本页。';
  $('newTask').disabled=$('episodesTab').disabled=$('sendBtn').disabled=true;await refreshJobs();return;
 }
 await loadSubtitleFonts();
 await loadDialogueBooks(prefs.dialogue_book_id);
 const names={'large-v3-turbo':'增强 · large-v3-turbo',medium:'进阶 · medium',small:'标准 · small',tiny:'快速试跑 · tiny'};
 $('modelSelect').innerHTML=d.models.length?d.models.map(m=>'<option value="'+esc(m.name)+'">'+esc(names[m.name]||m.name)+'</option>').join(''):
  '<option value="'+esc(d.recommended)+'">未安装字幕模型 · '+esc(d.recommended)+'</option>';
 $('modelSelect').value=d.recommended;applyEditingOptions(prefs);
 await recentProjects();
 const pid=local.get('fenjing.project');
 if(pid){try{showProject(await api('/api/drama/projects/'+pid))}catch(e){toast('上次的素材目录暂不可用，可重新选择')}}
 await initConversations();await refreshJobs();await loadMedia();window.syncConversation?.();
}catch(e){toast(e.message)}
finally{if(!state.outdated)$('sendBtn').disabled=state.busy;}
setInterval(refreshJobs,2500);
}

function applyTheme(theme){
 document.documentElement.dataset.theme=theme;local.set('fenjing.theme',theme);
 const light=theme==='light',button=$('themeToggle');button.innerHTML=(light?'☾':'☀')+'<span>'+(light?'暗色':'亮色')+'</span>';
 button.title=button.ariaLabel='切换'+(light?'暗色':'亮色')+'主题';button.setAttribute('aria-pressed',String(light));
}
$('themeToggle').onclick=()=>applyTheme(document.documentElement.dataset.theme==='light'?'dark':'light');
applyTheme(document.documentElement.dataset.theme==='light'?'light':'dark');

setTimeout(init,0);
