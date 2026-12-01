'use strict';
// 字体文件与精确预览由后端提供；浏览器字体只用于播放和拖动时的即时示意。
let subtitleFonts=[{id:'system-yahei',label:'微软雅黑',font_name:'Microsoft YaHei',note:'系统默认',url:null}];
const fontLoads=new Map();
function cleanSubtitleText(text){
 return String(text??'').replace(/\r\n?/g,'\n').replace(/[,，﹐､]/gu,' ')
  .replace(/[\p{P}\u0021-\u002f\u003a-\u0040\u005b-\u0060\u007b-\u007e]/gu,'')
  .split('\n').map(line=>line.replace(/[^\S\n]+/gu,' ').trim()).join('\n').trim();
}
function subtitleFontWeight(style){return Math.max(style.bold?700:400,subtitleFonts.find(f=>f.font_name===style.font_name)?.weight||400)}
const subtitlePresets=[
 {name:'参考短剧',font_name:'Source Han Serif SC Bold',font_size_ratio:.075,position_x_ratio:.5,position_y_ratio:.90,color:'#ffffff',outline_color:'#000000',outline:1,shadow:1.5,bold:true},
 {name:'经典对白',font_name:'Microsoft YaHei',color:'#ffffff',outline_color:'#000000',outline:2,shadow:1,bold:true},
 {name:'清晰黑体',font_name:'Source Han Sans SC',color:'#ffffff',outline_color:'#17202e',outline:2.5,shadow:1,bold:true},
 {name:'电影宋体',font_name:'Source Han Serif SC',color:'#fff3dd',outline_color:'#25221e',outline:1.5,shadow:1,bold:false},
 {name:'轻松综艺',font_name:'ZCOOL KuaiLe',color:'#ffe36b',outline_color:'#302840',outline:3,shadow:2,bold:false},
 {name:'古风手写',font_name:'Ma Shan Zheng',color:'#fff1d8',outline_color:'#382523',outline:1.5,shadow:1,bold:false},
 {name:'温柔叙事',font_name:'ZCOOL XiaoWei',color:'#ffffff',outline_color:'#5d526c',outline:2,shadow:1,bold:false}
];
async function loadSubtitleFonts(){subtitleFonts=(await api('/api/drama/fonts')).fonts;}
function loadBrowserFont(name){
 const font=subtitleFonts.find(f=>f.font_name===name);
 if(!font?.url)return Promise.resolve();
 if(!fontLoads.has(name)){
  const variants=[font,...subtitleFonts.filter(f=>f.ass_family===name&&f.url&&f!==font)];
  fontLoads.set(name,Promise.all(variants.map(variant=>{
   const face=new FontFace(name,'url("'+variant.url+'")',{weight:String(variant.weight||400)});
   return face.load().then(loaded=>{document.fonts.add(loaded)});
  })).catch(error=>{fontLoads.delete(name);throw error}));
 }
 return fontLoads.get(name);
}
function styleControls(container,prefix,style,onChange){
 const fields=[['font_size_ratio','字号 · 画面高度',1,35,.1,100,'%'],['position_x_ratio','水平位置',5,95,.5,100,'%'],['position_y_ratio','距顶部',8,98,.5,100,'%'],['outline','描边粗细',0,12,.5,1,'px'],['shadow','阴影距离',0,12,.5,1,'px']];
 const options=subtitleFonts.map(f=>'<option value="'+esc(f.font_name)+'" '+(f.font_name===style.font_name?'selected':'')+'>'+esc(f.label+' · '+f.note)+'</option>').join('');
 $(container).innerHTML='<div class="font-select-row"><div><label for="'+prefix+'-font_name">字幕字体</label><select id="'+prefix+'-font_name">'+options+'</select></div><button id="'+prefix+'-import" class="subtle" type="button">＋ 导入字体</button><input id="'+prefix+'-font_file" type="file" accept=".ttf,.otf" hidden></div>'+
 '<div class="preset-row" aria-label="字幕样式预设">'+subtitlePresets.filter(p=>subtitleFonts.some(f=>f.font_name===p.font_name)).map(p=>'<button type="button" data-preset="'+esc(p.name)+'">'+esc(p.name)+'</button>').join('')+'</div>'+
 '<div class="style-grid">'+fields.map(([k,title,min,max,step,mul,unit])=>'<div class="style-field '+(k==='font_size_ratio'?'font-size-field':'')+'"><label for="'+prefix+'-'+k+'">'+title+'<span class="number-unit"><input aria-label="'+title+'数值" id="'+prefix+'-'+k+'-number" type="number" min="'+min+'" max="'+max+'" step="'+step+'" value="'+(style[k]*mul).toFixed(1)+'"><span>'+unit+'</span></span></label><input id="'+prefix+'-'+k+'" type="range" min="'+min+'" max="'+max+'" step="'+step+'" value="'+style[k]*mul+'"></div>').join('')+'</div>'+
 '<div class="style-bottom"><label>文字 <input type="color" id="'+prefix+'-color" value="'+style.color+'"></label><label>描边 <input type="color" id="'+prefix+'-outline_color" value="'+style.outline_color+'"></label><label class="check"><input type="checkbox" id="'+prefix+'-bold" '+(style.bold?'checked':'')+'>加粗</label><button id="'+prefix+'-reset" class="subtle" type="button">恢复默认</button></div><p id="'+prefix+'-size-hint" class="hint size-hint"></p>';
 function updateHint(){ $(prefix+'-size-hint').textContent=style.font_size_ratio>.12?'大字号适合短句；请检查预览，文字过长可能超出画面。':'字号支持 1%–35%，也可以直接输入数值。'; }
 for(const[k,,min,max,,mul]of fields){
  const range=$(prefix+'-'+k),number=$(prefix+'-'+k+'-number');
  range.oninput=()=>{style[k]=Number(range.value)/mul;number.value=(style[k]*mul).toFixed(1);updateHint();onChange()};
  number.oninput=()=>{if(number.value===''||!number.validity.valid)return;style[k]=Number(number.value)/mul;range.value=number.value;updateHint();onChange()};
  number.onchange=()=>{const value=Number(number.value);style[k]=Math.min(max,Math.max(min,Number.isFinite(value)?value:min))/mul;range.value=style[k]*mul;number.value=(style[k]*mul).toFixed(1);updateHint();onChange()};
 }
 function changedFont(){loadBrowserFont(style.font_name).then(onChange).catch(()=>toast('浏览器字体载入失败，暂停后的精确预览仍以导出为准'));onChange()}
 function syncBold(){const fixed=(subtitleFonts.find(f=>f.font_name===style.font_name)?.weight||400)>=700;const checkbox=$(prefix+'-bold');if(fixed){style.bold=true;checkbox.checked=true}checkbox.disabled=fixed;checkbox.title=fixed?'该字体文件本身就是粗体':'加粗当前字体'}
 $(prefix+'-font_name').onchange=()=>{style.font_name=$(prefix+'-font_name').value;syncBold();changedFont()};
 for(const key of ['color','outline_color'])$(prefix+'-'+key).oninput=()=>{style[key]=$(prefix+'-'+key).value;onChange()};
 $(prefix+'-bold').onchange=()=>{style.bold=$(prefix+'-bold').checked;onChange()};
 $(prefix+'-reset').onclick=()=>{Object.assign(style,defaultStyle);styleControls(container,prefix,style,onChange);onChange()};
 $(container).querySelectorAll('[data-preset]').forEach(button=>button.onclick=()=>{const {name,...preset}=subtitlePresets.find(p=>p.name===button.dataset.preset);Object.assign(style,preset);styleControls(container,prefix,style,onChange);changedFont()});
 $(prefix+'-import').onclick=()=>$(prefix+'-font_file').click();
 $(prefix+'-font_file').onchange=async event=>{
  const file=event.target.files[0];if(!file)return;
  const button=$(prefix+'-import');button.disabled=true;button.textContent='正在导入…';
  try{
   if(file.size>32*1024*1024)throw Error('字体文件不能超过32MB');
   const form=new FormData();form.append('file',file);
   const response=await fetch('/api/drama/fonts/import',{method:'POST',body:form});const data=await response.json();
   if(!response.ok)throw Error(data.detail||'字体导入失败');
   await loadSubtitleFonts();style.font_name=data.font_name;
   styleControls(container,prefix,style,onChange);changedFont();toast('字体已导入，可用于预览和导出');
  }catch(error){toast(error.message)}finally{button.disabled=false;button.textContent='＋ 导入字体';event.target.value=''}
 };
 syncBold();updateHint();loadBrowserFont(style.font_name).catch(()=>{});
 const hint=document.createElement('p');hint.className='hint';hint.textContent='成片字幕：逗号换空格，其余标点去掉。参考短剧预设同时设置字号与位置，仍可自由调整。';$(container).append(hint);
}
function syncStyleControls(prefix,style){
 for(const k of ['font_size_ratio','position_x_ratio','position_y_ratio']){
  const range=$(prefix+'-'+k),number=$(prefix+'-'+k+'-number');if(range){range.value=style[k]*100;number.value=(style[k]*100).toFixed(1)}
 }
}
