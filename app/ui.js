"use strict";
const $=id=>document.getElementById(id);
const glyph={
project:'M13 2 4 14h7l-1 8 10-12h-7z',movie:'M3 4h18v16H3zM3 9h18M7 4l4 5M14 4l4 5M10 12l5 3-5 3z',music:'M9 18V5l11-2v13M9 18a3 3 0 1 1-3-3h3m11 1a3 3 0 1 1-3-3h3',
pc:'M3 4h18v12H3zM12 16v4M7 20h10',disk:'M5 5h14l3 9v5H2v-5l3-9zM2 14h20M16 16.5h.4M19 16.5h.4',lock:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v3',
home:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
inbox:'M4 4h16l2 10v5a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-5zM2 14h6l2 3h4l2-3h6M9 9l2 2 4-4',
folder:'M3 5a1 1 0 0 1 1-1h6l2 2h8a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM3 10h18',
history:'M3 11a9 9 0 1 1 2 7M3 5v6h5M12 7v5l3 2',
users:'M15 21v-2a5 5 0 0 0-5-5H8a5 5 0 0 0-5 5v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M16 4a4 4 0 0 1 0 7M17 14q5 1 5 7',
help:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 9a3 3 0 1 1 4 3q-1 .6-1 2M12 17h.01',
updown:'m7 9 5-5 5 5M7 15l5 5 5-5',pause:'M8 5v14M16 5v14',play:'M6 4l13 8-13 8z',
arrow:'M6 18 18 6M7 6h11v11', swap:'M3 8h17l-4-4M21 16H4l4 4',
ask:'M12 22C4 18 4 15 4 5l8-3 8 3c0 10 0 13-8 17zM9 12l2 2 4-5',
read:'M2 12q10-16 20 0-10 16-20 0zM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
always:'M14 2 4 14h7l-1 8 10-12h-7z', tick:'m4 12 5 5 11-11',right:'m9 6 6 6-6 6',
file:'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h4', code:'m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
edit:'m14 5 5 5M5 15 17 3l4 4L9 19l-6 2z', plus:'M12 5v14M5 12h14',
close:'m6 6 12 12M18 6 6 18',copy:'M9 9h12v12H9zM5 15H3V3h12v2',
refresh:'M20 10a8 8 0 1 0-1 6M20 4v6h-6', clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v5l3 2',
back:'M20 12H4l6 6M4 12l6-6', open:'M3 18V5h7l2 2h7v2M3 19l3-8h16l-3 8z',
save:'M5 3h12l4 4v14H3V3zM7 3v6h9V3M7 21v-7h10v7', ban:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M6 6l12 12',
};
const ic=k=>'<svg aria-hidden="true" class="ic" viewBox="0 0 24 24"><path d="'+glyph[k]+'"/></svg>';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const btn=(action,text,icon='',cls='')=>'<button class="btn '+cls+'" data-act="'+action+'">'+(icon?ic(icon):'')+esc(text)+'</button>';
const link=(action,text,icon='right')=>'<button class="link" data-act="'+action+'">'+esc(text)+ic(icon)+'</button>';
const tile=(icon,color='')=>'<span class="tile '+color+'">'+ic(icon)+'</span>';
const empty=(icon,title,msg)=>'<div class="empty">'+tile(icon)+'<b>'+esc(title)+'</b>'+esc(msg)+'</div>';
const pages={home:'工作台',inbox:'待审批',folder:'文件浏览',history:'活动记录',users:'连接管理',help:'使用帮助'};
const modes={ask:['手动批准','每次操作都由你确认',''],read:['自动只读','查阅文本、图片和目录','blue'],always:['自动读写','在只读基础上允许写入','teal'],project:['默认全部运行','含特效、素材导入与命令','teal']};
const statuses={pending:['待审批','amber'],running:['处理中','purple'],completed:['已完成','green'],denied:['已拒绝','bad'],expired:['已过期',''],failed:['失败','bad']};
let S=null,A=null,page='home',picked='',folder='.',chosen='',version='',timer,seq=0,confirmAction=null,waiting=false,working=false,queueId='',wrap=false,seen=new Set(),filter='',modalKey='';
function toast(s){clearTimeout(timer);$('toast').textContent=s;$('toast').className='show';timer=setTimeout(()=>$('toast').className='',3200)}
function fail(err){if($('modal').open&&$('err'))$('err').textContent=err.message;else toast(err.message)}
async function api(op,params={}){const r=await window.pywebview.api.call(op,{key:picked,...params});if(!r.ok)throw Error(r.error);return r.data}
function modal(title,body,actions='',fun=null,wide=false){
 const d=$('modal');modalKey=picked;confirmAction=fun;d.className=wide?'wide':'';
 d.innerHTML='<div class="headline"><h2>'+esc(title)+'</h2><button class="close" aria-label="关闭" data-act="cancel">'+ic('close')+'</button></div>'+body+'<div id="err" class="err" role="alert"></div>'+(actions?'<div class="actions">'+actions+'</div>':'');
 if(!d.open)d.showModal();
}
const cancel=()=>btn('cancel','取消');
function confirmBox(title,body,label,fn,risk=false){modal(title,body,cancel()+btn('yes',label,'',risk?'danger':'primary'),fn)}
window.confirmQuit=()=>modal('退出 Gemini Desk？','<p class="sub">将停止本机服务并取消待审批的请求。固定地址和授权配置会保留，再次启动即可重连。点击窗口 × 仅收起到托盘。</p>',btn('exit','退出服务','','danger')+btn('min','最小化','','primary'));
function nav(){
 let pending=S.requests.filter(r=>r.status==='pending'&&!r.auto).length;
 const items=keys=>keys.map(k=>'<button class="nav '+(page===k?'active':'')+'" data-act="go-'+k+'">'+ic(k)+pages[k]+(k==='inbox'&&pending?'<span class="num">'+pending+'</span>':'')+'</button>').join('');
 $('primary').innerHTML=items(['home','inbox','folder','history']);$('secondary').innerHTML=items(['users','help']);
 $('title').textContent=pages[page];$('status').className=S.online&&!S.paused?'online':'';
 $('status').innerHTML='<i></i>'+(S.error?'连接异常':!S.online?'连接中':S.paused?'已暂停':'固定地址在线');
 $('pause').innerHTML=ic(S.paused?'play':'pause')+(S.paused?'恢复':'暂停');$('pause').title=S.paused?'恢复接收':'暂停所有账号的请求';$('pause').disabled=!S.online;
 $('gemini').innerHTML='打开 Gemini '+ic('arrow');
 $('power').innerHTML=ic("ban")+"退出服务";
 $('identity').innerHTML='<button class="account" data-act="select"><span class="avatar">'+(picked?esc(A.name.slice(0,1).toUpperCase()):ic('users'))+'</span><span class="grow"><b class="clip">'+esc(A.name)+'</b><small>'+ (picked?S.links.length+' 个连接 · 切换':'添加 Google 账号')+'</small></span>'+ic('updown')+'</button>';
}
const fileicon=p=>mediaFile(p)?tile("movie","teal"):/\.(html?|js|py|css|vue|tsx?|jsx|json|gd|cpp|go|rs)$/i.test(p)?tile('code','blue'):tile('file');
const status=r=>'<span class="badge '+statuses[r.status][1]+'">'+statuses[r.status][0]+'</span>';
const heading=(s,end='')=>'<div class="heading"><h2>'+esc(s)+'</h2>'+end+'</div>';
function records(rs){
 return '<div class="list">'+(rs.length?rs.map(r=>'<button class="row" data-act="req-'+r.id+'">'+(r.op==='listing'?tile('folder','yellow'):fileicon(r.path))+'<span class="grow"><b class="clip">'+esc(r.path)+'</b><small class="clip">'+esc(r.name)+' · '+esc(r.action)+(r.status==='running'&&r.stage?' · '+esc(r.stage):'')+(r.auto?' · 自动':'')+'</small></span>'+status(r)+'<span class="time">'+esc(r.time)+'</span>'+ic('right')+'</button>').join(''):empty('history','暂无记录','文件操作会显示在这里。'))+'</div>';
}
function hero(){
 if(A.computer)return folderHero();
 const name=A.path.split(/[\\/]/).pop();return '<div class="hero"><svg viewBox="0 0 330 195" aria-hidden="true"><use href="#art"/></svg><div class="line eyebrow">'+ic('folder')+'当前工作区</div><h2 class="clip" title="'+esc(name)+'">'+esc(name)+'</h2><div class="path clip" title="'+esc(A.path)+'">'+esc(A.path)+'</div><div class="flex">'+btn('switch','切换工作区','swap')+btn('folderOS','打开文件夹','open')+'</div></div>';
}
const projectOf=x=>x.computer?(x.project||''):x.path;
const mediaFile=path=>S?.audiovisual?.includes((String(path).match(/\.[^\.\/]+$/)||[''])[0].toLowerCase());
function projectNotice(){
 if(!picked)return '<div class="notice line">关联账号后可以为项目设置自动运行。'+btn('go-users','连接管理','users')+'</div>';
 const p=projectOf(A),on=A.mode==='project';
 const control=A.missing?btn('switch','重新选择','swap'):!p?btn('setProject','选择项目','folder','primary'):on?btn('mode-ask','恢复手动批准','ask'):btn('mode-project','默认全部运行','always','primary');
 return '<section class="projectStrip '+(on?'enabled':'')+'">'+tile(on?'tick':p?'always':'folder',on?'teal':'')+'<div class="grow"><div class="line"><b>'+esc(A.name)+'</b><span class="badge '+(on?'green':'purple')+'">'+(on?'项目内自动运行':p?'当前项目':'此电脑')+'</span></div><div class="clip stripPath" title="'+esc(p)+'">'+esc(p||'选定项目后，可为它开启自动运行')+'</div></div>'+control+'</section><div class="sub noteProject">'+(p?'项目内可自动读写文件、处理视频和执行受支持的命令。':'保留已授权的本地固定盘。')+(A.computer?'跨项目操作逐次批准。':'切换项目后恢复手动批准。')+'</div>';
}
function inbox(list){
 const running=S.requests.filter(r=>r.status==='running');
 return projectNotice()+(running.length?heading('正在处理')+records(running):'')+
  (list.length?heading('等待确认 · 所有连接')+records(list):'<div class="card emptyQueue">'+empty('inbox','已全部处理','新的审批请求会出现在这里。')+'</div>');
}
async function setProject(){
 const key=picked,p=await api('pick');
 if(!p||picked!==key)return;
 confirmBox('将此文件夹设为项目？','<p class="sub"><b>'+esc(A.name)+'</b> 的相对路径将从这里开始。其他磁盘仍可逐次申请。选择项目会取消旧请求，审批方式恢复为手动。</p><div class="code">'+esc(p)+'</div>','设为当前项目',async()=>{
   await api('computer_project',{key,path:p});chosen='';folder='.';toast('已设为当前项目 · 手动批准');
 });
}
function enableProject(profile,request=''){
 const root=projectOf(profile);
 if(!root||profile.missing)throw Error('请先选择有效的项目文件夹。');
 const name=esc(profile.name), key=profile.id,base=profile.path;
 const scope='<p class="sub">只为 <b>'+name+'</b> 开启，范围限于下面的项目和子目录。</p><div class="code">'+esc(root)+'</div>';
 const text='<div class="detailsPC"><div>'+ic('always')+'<span><b>立即处理项目内待审批和后续请求</b><small>允许读写、搜索、图片与影音预览、素材包导入、特效、隔离绘图和受支持的开发命令。文件内容和取样可能发给 Gemini。</small></span></div><div>'+ic('lock')+'<span><b>跨项目仍需逐次批准</b><small>片段、字幕、配乐或输出位置只要有一项在项目外，就保留整次审批。无法删除文件或运行任意脚本。</small></span></div></div>';
 confirmBox('开启默认全部运行？',scope+text+'<p class="sub">设置随此连接保存。可在待审批页恢复手动批准。Google 端的提示由 Google 管理。</p>','开启并运行',async()=>{
   const result=await api('mode',{key,path:base,mode:'project',project:profile.project||'',request});
   toast(result.started?'项目自动运行已开启，已安排 '+result.started+' 项请求':'已开启项目内自动运行');
 });
}
function folderHero(){
 const root=projectOf(A),label=root?root.split(/[\\/]/).pop():'此电脑';
 return '<div class="hero heroPC"><svg viewBox="0 0 330 195" aria-hidden="true"><use href="#art"/></svg><div class="line eyebrow">'+ic('pc')+'此电脑 <i></i> '+esc(A.drives.join('  ·  '))+'</div><h2 class="clip" title="'+esc(label)+'">'+esc(label)+'</h2><div class="path clip" title="'+esc(root)+'">'+esc(root||'选一个项目作为默认工作区，保留跨盘访问')+'</div><div class="flex">'+btn('setProject',root?'更换项目':'选择项目','folder')+btn('drives','浏览磁盘','disk')+btn('switch','切换工作区','swap')+'</div></div>';
}
function approvalOptions(){
 const title=heading('审批方式',link('go-help','权限说明','help'));
 if(A.computer&&!A.project)return title+'<div class="line modeLock">'+tile('lock','blue')+'<span class="grow"><b>每次由你批准</b><small>先选一个项目，即可在项目内自动读写、处理视频和运行受支持的命令。</small></span>'+btn('setProject','选择项目','folder')+'</div>';
 const options=A.computer?['ask','project']:Object.keys(modes);
 return title+'<div class="modes '+(A.computer?'duo':'four')+'">'+options.map(k=>{
  const [t,desc,hue]=modes[k];
  return '<button data-act="mode-'+k+'" aria-pressed="'+(A.mode===k)+'" class="mode '+(A.mode===k?'selected':'')+'">'+tile(k,hue)+'<span><b>'+t+'</b><small>'+desc+'</small></span><span class="radio">'+(A.mode===k?ic('tick'):'')+'</span></button>'
 }).join('')+'</div>'+(A.computer?'<div class="sub noteProject">'+ic('lock')+' 自动运行只在项目内生效。跨盘或跨项目操作始终需要你批准。</div>':'');
}
function policies(){return approvalOptions()}
function home(){
 const waiting=S.requests.filter(r=>r.status==='pending'&&!r.auto);
 return (picked?'':'<div class="notice line">先在 Google 账号中添加 Gemini Desk。'+btn('go-users','开始关联','plus')+'</div>')+
 hero()+policies()+(waiting.length?heading('需要你的批准',link('go-inbox','查看全部'))+records(waiting.slice(-2)):S.requests.length?heading('最近活动',link('go-history','全部记录'))+records(S.requests.slice(0,4)):heading(A.computer&&!A.project?'已授权磁盘':'工作区文件',link('go-folder','浏览全部'))+'<div id="quick" class="list"><div class="loading">正在读取目录…</div></div>');
}
async function quick(){
 const id=++seq,base=A.path,dir=await api('browse',{base,path:A.project||'.'});
 if(id!==seq||!$('quick'))return;
 $('quick').innerHTML=dir.items.slice(0,4).map(item=>'<button class="row" data-act="quick" data-p="'+esc(item)+'">'+(A.computer&&!A.project?tile('disk','blue'):item.endsWith('/')?tile('folder','yellow'):fileicon(item))+'<span class="grow"><b class="clip">'+esc(item.replace(/\/$/,''))+'</b></span><small>'+(A.computer&&!A.project?'本地固定盘':item.endsWith('/')?'文件夹':'预览')+'</small>'+ic('right')+'</button>').join('')||empty('folder','工作区已就绪','在 Gemini 对话中输入 @ 并选中 Gemini Desk，即可开始。');
}
function accountRow(x,list=false){
 return '<div class="row '+(x.id===picked?'current':'')+'"><span class="avatar">'+esc(x.name[0].toUpperCase())+'</span><span class="grow"><b class="clip">'+esc(x.name)+'</b><small class="clip" title="'+esc(x.project||x.path)+'">'+esc(x.id.slice(-8))+' · '+esc(x.project||x.path)+'</small></span><span class="badge purple">'+modes[x.mode][0]+'</span>'+(list?btn('use-'+x.id,x.id===picked?'已选择':'切换'):btn('manage-'+x.id,'管理'))+'</div>';
}
function connections(){
 return '<div class="card"><div class="line"><h2 class="grow">已关联的账号</h2><span class="badge green">'+S.links.length+' 个连接</span></div><p class="sub">关联后可给账号添加备注名。每个连接独立保存工作区和文件审批方式。</p><div class="list">'+(S.links.map(x=>accountRow(x)).join('')||empty('users','还没有连接','按下方步骤关联一个账号。'))+'</div></div>'+
 '<div class="card"><div class="line"><h2 class="grow">固定地址 · 添加 Google 账号</h2>'+link('setup','连接设置')+'</div><p class="sub">1　复制下方地址，在浏览器切换到需要关联的 Google 账号。进入“关联的应用”，点击“自定义”。</p><div class="pairbox"><input readonly aria-label="MCP 地址" value="'+esc(S.origin)+'" placeholder="等待 HTTPS 隧道…">'+btn('copy','复制地址','copy')+btn('connect','关联应用','arrow','primary')+'</div>'+
 '<p class="sub">2　粘贴地址并完成 Google 授权。将授权网页的 One-time request code 填在这里。</p><div class="pairbox"><input type="password" id="token" autocomplete="off" placeholder="一次性配对码" maxlength="100">'+btn('pair','确认配对','tick','primary')+'</div><div id="pairInfo"></div><p class="sub">3　返回原授权页，点击 Continue to application，再保存 Gemini Desk。请勿把配对码发送到聊天中。</p></div><div class="notice">固定地址由 ngrok 账号提供。关闭窗口会收起到托盘。使用原账号和原地址重新启动时，只要 Google 授权有效就能恢复。</div>';
}
function help(){
 return '<div class="card"><h2>Gemini Desk 4.4 · 开始使用</h2><ol><li>在连接管理里添加账号。关联成功后，在左下角选择对应连接。</li><li>回到工作台，选定项目文件夹和审批方式。工作区切换后原有待审批请求会取消。</li><li>在 Gemini 输入 <b>@Gemini Desk</b>，从候选列表中点选，再说出你的任务。</li></ol><div class="code">请在本机工作区创建 demo/index.html，实现一个离线记事本。用 write_text 保存，并告诉我校验结果。</div><div class="flex">'+btn('gemini','打开 Gemini','arrow','primary')+btn('go-users','连接管理','users')+'</div></div>'+
 '<div class="card"><h2>常见问题</h2>'+[
 ['如何同时使用项目和其他磁盘？','在工作台切换到“此电脑”，核对盘符后点“选择项目”。此时 list_files(".")、相对文件名、搜索和命令都从项目开始，跨项目用 D:/素材 等路径逐次申请。切换项目会取消原项目的待处理请求。'],
 ['怎样减少重复确认？','在待审批页选“默认全部运行”并核对连接和项目。已排队的同项目请求和新请求都会自动处理，包括受支持的命令和影音操作。恢复手动批准即可关闭。单文件夹还可只自动读取或读写文本、图片和目录，命令和影音处理需单独批准。Google 侧的确认由 Google 管理。'],
 ['怎样制作动态特效？','先让 Gemini 用 list_files 读取 video_effects。可加行书或粗体标题、14° 斜切分屏、漫画切入、红白过渡、粒子和音乐频谱。自定义绘图只接收时间和音频数据，返回图层指令，不能调用系统命令。落在项目内的 ZIP 素材包可用 import_assets 导入，会忽略脚本和其他不支持的文件。'],
 ['怎样做视频？','先让 Gemini 用 inspect_media 查看素材，指定一个时间点可看大图。用 render_video 取片段、变速、拼接、调音量、加配乐或中文字幕。支持完整画面与裁切铺满、淡入淡出、横竖屏。每次最多 32 段、30 分钟，导出新 MP4，最高 1920×1080 或 1080×1920。成片完整解码后返回抽帧、校验值和提示。'],
 ['能看懂什么？','抽帧是带时间码的真实图像，默认 6 帧，可指定 1 至 12 个时间点。音量统计默认取前 30 秒，可显式申请从指定时间起最多 12 秒的试听。Gemini 可能只拿到文字。4.2 会返回本机 OCR、关键帧描述和时间码，抽样推断可能出错。指定转写起点可用本机 Whisper 转写 1 到 120 秒。'],
 ['支持哪些影音格式？','视频支持 '+(S.formats?.video||[]).join(' ')+'。音频支持 '+(S.formats?.audio||[]).join(' ')+'。文件浏览可在本机播放片段，支持 UTF-8 SRT 字幕。单个影音文件上限 64 GiB，实际能否读取还取决于编码。'],
 ['能读图和执行哪些命令？','read_image 返回 PNG、JPEG、GIF、BMP、WebP 的图像预览，动图只传首帧。search_text 支持跨文件搜索。run_shell 支持单条 ffprobe、ffmpeg -version、Get-Location、Get-ChildItem [目录]、Get-FileHash 文件、Get-Content 文件、Test-Path 文件、python --version、python -m py_compile 文件.py、node --version、node --check 文件.js。此电脑模式可另用 ps: 提交完整 PowerShell，必须逐次批准。可让 Gemini 用 Get-Command 查询工具并记录到项目 TOOLS.md。检查结果请看 exit_code。'],
 ['换账号还能用吗？','在新账号的关联应用中添加同一地址并配对。新连接从手动批准开始。这里按授权连接区分账号，Google 不会把邮箱传给本机，请用备注名区分。账号需要有自定义 MCP 应用入口。'],
 ['Gemini 显示 pending 怎么办？','在“待审批”里核对文件和操作。批准后在原对话重新 @ 选择 Gemini Desk，让它用 request_status 查询该请求编号。审批有效期 4 分钟，running 表示本机仍在处理，可在活动记录查看进度。回执从完成时起保留约 15 分钟。'],
 ['如何查看文件或恢复旧版？','文件浏览可在本窗口预览视频、音频、图片和 UTF-8 文本，不会执行脚本。覆盖前自动备份。点击下方“打开备份”，每个时间目录的 path.txt 记录原相对路径，original.bin 是原件。暂停后按原名称另存回项目即可。'],
 ['本地权限的边界是什么？','普通文件接口排除系统和应用数据目录、常见凭据路径、隐藏项、其他用户目录及重解析点。普通文件也可能含有私人信息，批准前请核对具体路径。文本工具按内容读取 UTF-8 文件，扩展名不限。图片和影音预览支持各自的格式。文本上限 256 KiB，图片上限 16 MiB。支持查看、搜索、写入、精确替换、语法检查和受限开发命令。禁止删除、隐藏路径和符号链接。读取会把内容交给 Gemini。请不要向它开放含密钥或私人信息的项目。'],
 ['暂停、退出和重启有什么区别？','暂停会拒绝排队中的请求，保留当前连接。点 × 会收起到系统托盘。双击托盘图标或桌面快捷方式即可打开。退出会停止服务。重新打开时会使用同一 ngrok 账号的固定地址并恢复有效授权，无需重复配对。Google 授权过期或被撤销时需要重新关联。']
 ].map(([t,p],i)=>'<details '+(i?'':'open')+'><summary>'+t+'</summary><p>'+p+'</p></details>').join('')+'<div class="flex">'+btn('backup','打开备份','history')+'</div></div>';
}
function files(){
 return '<div class="line" style="margin-bottom:14px">'+btn('up','上一级','back')+(A.project?btn('toProject','项目','folder')+btn('drives','磁盘','disk'):'')+'<span class="grow clip" title="'+esc(A.path)+'">'+esc(folder==='.'?A.path:folder)+'</span>'+btn('refresh','刷新','refresh')+btn('backup','备份','history')+'</div><div class="box files"><div id="tree" class="tree"></div><div class="reader" id="reader">'+empty('file','选择文件查看内容','只在本机预览，不运行文件。')+'</div></div>';
}
async function browse(){
 let id=++seq,base=A.path;
 const d=await api('browse',{base,path:folder});if(id!==seq||!$('tree'))return;
 const items=d.items.sort((a,b)=>Number(b.endsWith('/'))-Number(a.endsWith('/'))||a.localeCompare(b,'zh-CN'));
 $('tree').innerHTML=items.map(p=>'<button class="folder '+(p===chosen?'picked':'')+'" data-act="item" data-p="'+esc(p)+'" title="'+esc(p)+'">'+ic(A.computer&&folder==='.'?'disk':p.endsWith('/')?'folder':mediaFile(p)?'movie':'file')+'<span class="clip">'+esc(p.replace(/\/$/,'').split('/').pop())+'</span></button>').join('')||'<div class="empty">没有可预览的文件</div>';
 if(d.truncated)$('tree').insertAdjacentHTML('beforeend','<div class="sub">仅显示部分条目</div>');
 if(chosen&&items.includes(chosen)){
  if(mediaFile(chosen))$('reader').innerHTML=empty('movie','正在分析素材','正在读取本机画面和音量。');
  const f=await api('preview',{base,path:chosen});if(id!==seq||!$('reader'))return;
  if(f.media){shownMedia=f.media;$('reader').innerHTML=mediaBox(shownMedia);return}
  if(f.data&&['image/png','image/jpeg'].includes(f.mime)){
    $('reader').innerHTML='<div class="line readhead"><span class="grow clip">'+esc(chosen)+'</span><small>'+f.width+' × '+f.height+'</small></div><div class="media"><img id="pic" alt="图片预览"></div>';
    $('pic').src='data:'+f.mime+';base64,'+f.data;return
  }
  $('reader').innerHTML='<div class="line readhead"><span class="grow clip" title="'+esc(chosen)+'">'+esc(chosen.split('/').pop())+'</span><small>'+f.lines+' 行 · '+(f.size/1024).toFixed(1)+' KB</small>'+link('wrap','换行','swap')+'</div><pre id="source"></pre>';
  $('source').textContent=f.text;$('source').classList.toggle('wrap',wrap);
 }
}
function render(){
 seq++;nav();
 const alert=A.missing?'<div class="notice warn line">原工作区已移走或目录身份发生变化。该连接已停止文件访问。'+btn('switch','重新选择')+'</div>':!S.online?'<div class="notice warn line">'+esc(S.error||S.detail||'正在连接固定地址')+btn('setup','设置 ngrok')+(S.configured?btn('retry','重试'):'')+'</div>':S.error?'<div class="notice warn">'+esc(S.error)+'</div>':S.paused?'<div class="notice warn">已暂停所有连接，恢复后才能接收新请求。</div>':'';
 const list=S.requests.filter(r=>r.status==='pending'&&!r.auto).reverse();
 $('view').innerHTML=alert+({home,folder:files,users:connections,help,history:()=>'<div class="sub" style="margin-bottom:14px">最近 15 分钟 · 所有连接</div>'+records(S.requests),inbox:()=>inbox(list)}[page])();
 if(page==='folder')browse().catch(e=>{if($('reader'))$('reader').innerHTML=empty('ban','预览失败',e.message);fail(e)});
 if(page==='home'&&$('quick')&&!A.missing)quick().catch(e=>{if($('quick'))$('quick').textContent=e.message});
}
function go(p){page=p;render();document.querySelector('main').scrollTop=0}
async function sync(force=false){
 if(waiting&&!force)return;
 let n=++queueId;waiting=true;
 try{
  let x=await api('state');if(n!==queueId)return;
  const sig=JSON.stringify([x.v,x.online,x.error,x.detail,x.configured,x.links,x.default,x.paused,x.requests.map(r=>r.id+r.status)]);
  if($('ttl')){let req=x.requests.find(r=>r.id===$('ttl').dataset.id);$('ttl').textContent=req?.status==='pending'?req.ttl+' 秒后过期':'此请求已结束'}
  if(sig===version&&!force)return;
  const before=A,pathOld=A?.path;
  const next=x.links.find(k=>k.id===picked)||x.links[0]||{id:'',name:'未关联账号',path:x.default,mode:'ask'};
  if(next.id!==picked||pathOld!==next.path||before?.project!==next.project){folder=next.project||'.';chosen=''}
  picked=next.id;A=next;S=x;version=sig;
  const incoming=x.requests.filter(r=>r.status==='pending'&&!r.auto&&!seen.has(r.id));seen=new Set(x.requests.map(r=>r.id));
  const stage=$('modal').open&&$('stage');if(stage){const job=x.requests.find(r=>r.id===stage.dataset.id);if(job?.status==='running')stage.textContent=job.stage||'正在处理';else if(job)await detail(job.id);else $('modal').close()}
  if(page==='folder'&&!force&&before?.id===picked&&pathOld===next.path&&before?.project===next.project&&!next.missing){nav()}else if(page==='users'&&($('token')?.value||document.activeElement===$('token'))&&!force&&before?.id===picked){nav()}else{render()}
  if(incoming.length&&!$('modal').open&&page!=='users')await detail(incoming.at(-1).id);
 }finally{if(n===queueId)waiting=false}
}
const driveChips=names=>'<div class="driveChips">'+names.map(x=>'<span>'+ic('disk')+esc(x)+'</span>').join('')+'</div>';
function pickWorkspace(){
 const single='<button data-act="choose" class="scopeOption">'+tile('folder','yellow')+'<span><b>单个文件夹</b><small>选择一个项目，可设自动批准</small></span>'+ic('right')+'</button>';
 const pc=picked?'<button class="scopeOption pcOpt" data-act="reviewPC">'+tile('pc','blue')+'<span><b>此电脑</b><small>跨本地固定盘读写，逐次批准</small></span>'+ic('right')+'</button>':'';
 const recent=Array.from(new Set([...(A.computer||A.missing?[]:[A.path]),...S.recent]));
 const rows=recent.map(p=>'<button class="row" data-act="recent" data-p="'+esc(p)+'">'+tile('folder','yellow')+'<span class="grow"><b>'+esc(p.split(/[\\/]/).pop())+'</b><small class="pathtext">'+esc(p)+'</small></span>'+(p===A.path&&!A.missing?ic('tick'):ic('right'))+'</button>').join('');
 modal('切换工作区','<p class="sub">'+(picked?'仅更改 <b>'+esc(A.name)+'</b> 的权限。切换会取消这个连接的待审批请求。':'先选择项目，关联账号后还可选择“此电脑”。')+'</p><div class="scopeOptions">'+single+pc+'</div><div class="muted" style="margin-top:18px">最近使用的文件夹</div><div class="list">'+rows+'</div>','',null,true);
}
async function reviewPC(){
 const owner=picked,profile=A;
 const x=await api('computer_review');
 if(owner!==picked||!$('modal').open)return;
 const what='<p class="sub"><b>'+esc(profile.name)+'</b> 可以请求访问下列本地固定盘中的普通文件。</p>'+driveChips(x.drives);
 const note='<div class="detailsPC"><div>'+ic('ask')+'<span><b>从手动批准开始</b><small>保留可用的项目文件夹。可另行为项目开启自动运行，跨项目仍需逐次批准。批准读取的内容会发给 Gemini。</small></span></div><div>'+ic('lock')+'<span><b>保留保护范围</b><small>排除系统目录、应用数据、常见密钥路径、其他用户目录和链接。普通接口不支持删除。单独批准的 PowerShell 可越过这些限制，访问全机、联网或删除文件。</small></span></div></div>';
 modal('开启此电脑？',what+note+'<p class="sub">权限会保存在此连接中。切回单个文件夹即可关闭，之后新增的磁盘需要重新确认。</p>',btn('switch','返回')+btn('yes','开启此电脑','pc','primary'),async()=>{await api('computer_enable',{key:owner,token:x.token});folder='.';chosen='';page='home';toast('已开启此电脑，每次操作都需要你批准')});
}
function switchTo(path){
 if(!path)return;
 if(path===A.path&&!A.missing&&!A.computer){$('modal').close();return}
 confirmBox('使用这个工作区？','<p class="sub">'+esc(A.name)+' 将只能处理下方文件夹中的受支持文件。原工作区的待审批请求会取消，权限恢复为手动批准。</p><div class="code">'+esc(path)+'</div>','切换工作区',async()=>{await api('switch',{path});toast('工作区已切换，当前为手动批准')})
}
function policy(mode,fn){
 const note=mode==='always'?'目录、图片、文本读取、搜索、语法检查、创建和修改将自动放行，可能把本地文件内容发给 Gemini。':'目录、图片、文本读取、搜索和语法检查将自动放行，文件内容可能发给 Gemini。写入仍需逐次批准。';
 confirmBox('开启“'+modes[mode][0]+'”？','<p class="sub">仅对 '+esc(A.name)+' 和下面的文件夹生效。'+note+'</p><div class="code">'+esc(A.path)+'</div><p class="sub">命令和影音处理仍需逐次批准。切回手动批准、切换目录或断开连接即可取消。Google 端的权限单独设置。</p>','确认开启',fn);
}
function observations(m){
 const reports=(m.frames||[m]).filter(f=>f.ocr||f.caption_en);
 const missing=m.local_analysis?.ocr_error||m.local_analysis?.caption_error;
 const visual=reports.map(f=>'<div class="observation"><b>'+esc(f.timecode||'图片')+'</b><div>'+(f.ocr?'<span>文字</span>'+esc(f.ocr):'')+(f.ocr&&f.caption_en?'<br>':'')+(f.caption_en?'<span>描述</span>'+esc(f.caption_en):'')+'</div></div>').join('');
 const words=(m.speech?.segments||[]).map(f=>'<div class="observation"><b>'+esc(f.start)+' s</b><div>'+esc(f.text)+'</div></div>').join('');
 if(!m.local_analysis&&!m.speech)return '';
 const title=words?'语音转写':'画面识别';
 return '<div class="observed"><div class="line"><b>'+title+'</b><small>本机模型 · 结果供核对</small></div>'+visual+words+(!visual&&!words?'<p class="sub">'+(m.speech?'这段没有识别出清晰的语音。':'没有可确认的文字或描述，可换一个时间点。')+'</p>':'')+(missing?'<small>'+esc(missing)+'</small>':'')+'</div>';
}
function recognitionTools(m){
 const analyze=m.video?btn('analyze','识别画面','read'):'';
 const speech=m.audio&&S.recognition?.speech?btn('transcribe','转写 30 秒','music'):'';
 return '<div class="flex localTools">'+analyze+speech+btn('copyTask','复制任务提示','copy')+'</div>';
}
let mediaWorking=-1;
function mediaSummary(m){
 if(m.width&&!m.video)return '<div class="metaTags"><span>'+esc(m.width)+' × '+esc(m.height)+'</span></div>';
 const v=m.video,a=m.audio;
 const tags=[v&&(v.width+' × '+v.height),v&&v.fps&&v.fps+' fps',v&&v.codec?.toUpperCase(),a?a.codec?.toUpperCase()+' · '+a.channels+' 声道':'无音轨',a?.mono_peak_dbfs!=null?'抽样峰值 '+a.mono_peak_dbfs+' dBFS':'',m.verified?'完整解码通过':''];
 return '<div class="metaTags">'+tags.filter(Boolean).map(t=>'<span>'+esc(t)+'</span>').join('')+'</div>';
}
function evidencePic(m){
 return m.data&&['image/jpeg','image/png'].includes(m.mime)?'<img class="evidencePic" alt="带时间码的画面或音量波形" src="data:'+m.mime+';base64,'+m.data+'">':'<div class="sub">没有可显示的画面。</div>';
}
let shownMedia=null;
function mediaBox(m){
 const audio=!m.video;
 return '<div class="mediaScroll"><div class="line readhead">'+ic(audio?'music':'movie')+'<span class="grow clip" title="'+esc(chosen)+'">'+esc(chosen.split('/').pop())+'</span><small>'+esc(m.duration)+' 秒</small></div><div class="mediaPad">'+mediaSummary(m)+
 '<button class="mediaStill" data-act="magnify" title="放大预览">'+evidencePic(m)+'</button><div class="frameMarks">'+(m.frames||[]).map(f=>'<button data-act="jumpFrame" data-p="'+esc(f.seconds)+'">'+esc(f.timecode.replace(/^00:/,''))+'</button>').join('')+'</div>'+
 '<div class="cueTools"><input id="cue" aria-label="起始时间" placeholder="秒数或 01:23.5"><button class="btn" data-act="seek">'+ic('refresh')+(audio?'看波形':'取帧')+'</button>'+btn('playSample',audio?'试听 12 秒':'播放 15 秒','play','primary')+'</div>'+recognitionTools(m)+'<div id="player"></div>'+observations(m)+'<div class="line metaFoot"><small class="grow">本机预览 · 不上传</small>'+link('locate','所在文件夹','open')+'</div></div></div>';
}
async function mediaControl(cmd,val){
 const id=seq,base=A.path,path=chosen;
 if(cmd==='copyTask'){await api('copy_video_task',{base,path});toast('提示已复制，粘贴到 Gemini 后补充剪辑要求');return}
 if(cmd==='locate'){await api('locate_media',{base,path});return}
 if(cmd==='magnify'){if(shownMedia)modal('抽样预览',evidencePic(shownMedia)+mediaSummary(shownMedia),btn('cancel','关闭'),null,true);$('modal').classList.add('zoomed');return}
 const field=$('cue');if(!field)return;
 const input=cmd==='jumpFrame'?val:field.value.trim();
 if(cmd==='playSample'){
   $('player').innerHTML='<div class="loading">正在生成本机预览…</div>';
   try{
    const clip=await api('play_media',{base,path,timestamp:input});
    if(id!==seq||!$('player'))return;
    const el=document.createElement(clip.mime==='audio/wav'?'audio':'video');
    el.controls=true;el.autoplay=true;el.disablePictureInPicture=true;el.setAttribute('controlsList','nodownload');
    el.src='data:'+clip.mime+';base64,'+clip.data;
    $('player').replaceChildren(el);el.scrollIntoView({block:'nearest'});
   }catch(e){if(id===seq&&$('player'))$('player').textContent=e.message;throw e}
   return
 }
 $('player').innerHTML='<div class="loading">'+(cmd==='analyze'?'本机正在识别画面…':cmd==='transcribe'?'正在本机转写语音…':'正在提取画面和音量…')+'</div>';
 try{
   const result=await api('preview',{base,path,timestamps:input,analyze:cmd==='analyze',speech:cmd==='transcribe'});
   if(id!==seq||!$('reader'))return;
   shownMedia=result.media;$('reader').innerHTML=mediaBox(shownMedia);$('cue').value=input;
   if(document.querySelector('.observed'))document.querySelector('.observed').scrollIntoView({block:'nearest'});
 }catch(e){if(id===seq&&$('player'))$('player').textContent=e.message;throw e}
}
async function detail(id){
 const r=S.requests.find(x=>x.id===id);if(!r)throw Error('请求已过期');
 const d=await api('details',{id}),owner=S.links.find(x=>x.id===r.owner);
 const can=r.status==='pending'&&!r.auto,canProject=can&&d.eligible&&owner&&owner.mode!=='project';
 const scope=r.computer?(d.eligible?'当前项目 · '+(owner?.project||''):'此电脑 · 仅批准本次请求'):r.base;
 const summary='<div class="line">'+status(r)+'<span>'+esc(r.name)+'</span><span class="grow"></span><small class="mono">'+esc(id.slice(-6))+'</small>'+(can?'<small id="ttl" data-id="'+id+'">'+r.ttl+' 秒后过期</small>':'')+'</div><div class="pathtext sub">'+esc(scope)+'</div><h3 class="pathtext">'+esc(r.path)+'</h3>';
 const result=d.media?mediaSummary(d.media)+evidencePic(d.media)+observations(d.media)+(d.media.warnings||[]).map(t=>'<p class="sub">'+esc(t)+'</p>').join('')+(d.media.audio_data?'<audio controls src="data:audio/wav;base64,'+d.media.audio_data+'"></audio>':''):'';
 const run=r.status==='running'?'<div class="notice line" id="stage" data-id="'+id+'">'+esc(d.stage||'正在处理')+'</div>':'';
 const controls=can?btn('reject-'+id,'拒绝','','danger')+'<span class="grow"></span>'+(canProject?btn('auto-'+id,'默认全部运行','always'):'')+btn('allow-'+id,r.op==='powershell'?'确认执行完整命令一次':'仅允许一次','tick',r.op==='powershell'?'danger':'primary'):
  (d.can_stop?btn('stopjob-'+id,'停止处理','ban','danger'):'')+(d.media?btn('review-'+id,'在文件浏览中查看','play','primary'):'')+btn('cancel','关闭');
 modal(r.action,summary+run+result+'<pre>'+esc(d.text)+'</pre>'+(d.error?'<div class="err">'+esc(d.error)+'</div>':'')+(d.sha?'<small class="mono pathtext">SHA-256 '+esc(d.sha)+'</small>':''),controls,null,true);
}
function manage(id){
 const x=S.links.find(y=>y.id===id);if(!x)return;
 modal('连接设置','<p class="sub">本机备注名 · 连接尾号 '+esc(x.id.slice(-8))+'</p><div class="pairbox"><input id="nickname" maxlength="30" value="'+esc(x.name)+'">'+btn('rename-'+id,'保存')+'</div><div class="code">'+esc(x.project||x.path)+'</div><p class="sub">当前为'+modes[x.mode][0]+'。在工作台中更换文件夹和审批方式。</p>',btn('remove-'+id,'断开连接','','danger')+'<span class="grow"></span>'+btn('use-'+id,'在工作台管理','right','primary'))
}
async function action(cmd,b){
 const d=$('modal'),val=b.dataset.p||'';
 const suffix=cmd.slice(cmd.indexOf('-')+1);
 if(cmd==='power'){window.confirmQuit();return}
 if(cmd==='setup'||cmd==='retry'){await api(cmd);toast(cmd==='setup'?'已打开本机 ngrok 设置':'正在重试');return}
 if(cmd==='cancel'){d.close();return}
 if(cmd==='yes'){
   if(picked!==modalKey)throw Error('连接已切换，请重新确认。');
   await confirmAction();d.close();await sync(true);return
 }
 if(cmd.startsWith('go-')){if(suffix==='folder'&&page!=='folder'){folder=A.project||'.';chosen=''}go(suffix);return}
 if(cmd==='exit'||cmd==='min'){d.close();await api(cmd==='exit'?'exit':'minimize');return}
 if(cmd==='pause'){
  if(S.paused){await api('pause',{value:false});await sync(true)}
  else confirmBox('暂停所有账号？','<p class="sub">未批准的操作将被拒绝，进行中的影音任务会停止。当前账号关联和权限设置会保留。</p>','暂停接收',()=>api('pause',{value:true}));
  return
 }
 if(cmd==='folderOS'||cmd==='backup'){await api(cmd==='folderOS'?'folder':'backup',{base:A.path});return}
 if(cmd==='gemini'||cmd==='connect'){await api('open',{connect:cmd==='connect'});return}
 if(cmd==='copy'){await api('copy');toast('MCP 地址已复制');return}
 if(cmd==='pair'){
   const code=$('token').value.trim();if(!code)throw Error('请输入一次性配对码。');
   confirmBox('确认由你发起？','<p class="sub">只有在刚刚从自己的 Google 账号发起关联时才应确认。新连接默认手动批准。</p>','确认配对',async()=>{await api('pair',{code});if($('token'))$('token').value='';toast('已配对，请返回授权页点击 Continue to application')});return
 }
 if(cmd==='select'){
   if(!picked){go('users');return}
   modal('选择连接','<p class="sub">切换这里的连接只改变当前管理对象。其他账号会继续使用各自的设置。</p><div class="list">'+S.links.map(x=>accountRow(x,true)).join('')+'</div>',btn('add','添加或管理账号','users'),null,true);return
 }
 if(cmd==='add'){d.close();go('users');return}
 if(cmd.startsWith('manage-')){manage(suffix);return}
 if(cmd.startsWith('rename-')){await api('rename',{key:suffix,name:$('nickname').value});d.close();await sync(true);toast('备注已保存');return}
 if(cmd.startsWith('remove-')){
  const x=S.links.find(z=>z.id===suffix);
  confirmBox('断开 '+x.name+'？','<p class="sub">只撤销这个连接的本机授权。其他连接和磁盘上的文件保持不变。之后可从 Google 关联应用列表中移除它。</p>','断开连接',()=>api('revoke',{key:x.id}),true);return
 }
 if(cmd.startsWith('use-')){
   picked=suffix;folder=S.links.find(x=>x.id===suffix)?.project||'.';chosen='';page='home';d.close();await sync(true);return
 }
 if(cmd==='switch'){pickWorkspace();return}
 if(cmd==='reviewPC'){await reviewPC();return}
 if(cmd==='drives'||cmd==='toProject'){folder=cmd==='drives'?'.':A.project||'.';chosen='';go('folder');return}
 if(cmd==='setProject'){await setProject();return}
 if(['locate','magnify','copyTask'].includes(cmd)){await mediaControl(cmd,val);return}
 if(['seek','jumpFrame','playSample','analyze','transcribe'].includes(cmd)){
   if(mediaWorking===seq){toast('当前预览仍在处理中');return}
   const current=seq;mediaWorking=current;
   mediaControl(cmd,val).catch(e=>{if(seq===current)fail(e)}).finally(()=>{if(mediaWorking===current)mediaWorking=-1});
   return
 }
 if(/^(auto|stopjob|review)-/.test(cmd)){
  const r=S.requests.find(x=>x.id===suffix),owner=S.links.find(x=>x.id===r?.owner);if(!r||!owner)throw Error('请求已过期');
  if(cmd.startsWith('auto-')){enableProject(owner,r.id);return}
  if(cmd.startsWith('stopjob-')){await api('cancel_media',{key:r.owner,id:r.id});d.close();await sync(true);return}
  picked=owner.id;A=owner;d.close();chosen=r.path;folder=chosen.includes('/')?chosen.slice(0,chosen.lastIndexOf('/')):'.';go('folder');return
 }
 if(cmd==='choose'){switchTo(await api('pick'));return}
 if(cmd==='recent'){switchTo(val);return}
 if(cmd.startsWith('mode-')){
   if(!picked){go('users');toast('关联账号后可以设置自动批准');return}
   if(suffix===A.mode)return;
   if(suffix==='project'){enableProject(A);return}
   if(A.computer&&suffix!=='ask')return;
   const base=A.path, apply=async()=>{await api('mode',{path:base,mode:suffix});toast('已切换为'+modes[suffix][0])};
   if(suffix==='ask'){await apply();await sync(true)}else policy(suffix,apply);
   return
 }
 if(cmd.startsWith('req-')){await detail(suffix);return}
 if(/^(allow|reject)-/.test(cmd)){
   const r=S.requests.find(x=>x.id===suffix);if(!r)throw Error('请求已过期');
   const allow=cmd.startsWith('allow-');
   await api('decision',{key:r.owner,id:r.id,allow});toast(allow?'已批准操作':'已拒绝操作');d.close();await sync(true);return
 }
 if(cmd==='item'||cmd==='quick'){
   if(val.endsWith('/')){folder=val.slice(0,-1);chosen=''}else{chosen=val;folder=val.includes('/')?val.slice(0,val.lastIndexOf('/')):'.'}
   go('folder');return
 }
 if(cmd==='up'){if(folder==='.')return;folder=folder.includes('/')?folder.slice(0,folder.lastIndexOf('/')):'.';chosen='';render();return}
 if(cmd==='refresh'){render();return}
 if(cmd==='wrap'){wrap=!wrap;$('source').classList.toggle('wrap',wrap);return}
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b||!S||working)return;
 working=true;try{await action(b.dataset.act||b.id,b)}catch(e){fail(e)}finally{working=false}
});
document.addEventListener('dragover',e=>e.preventDefault());
document.addEventListener('drop',e=>e.preventDefault());
window.addEventListener('pywebviewready',()=>{sync(true).catch(fail);setInterval(()=>{if(!working)sync().catch(fail)},850)});

async function loadTheme(){
 const picker=$('theme');
 const apply=async()=>{
   const value=picker.value;
   const effective=value==='system'?await api('system_theme'):value;
   if(picker.value===value)document.documentElement.dataset.theme=effective;
 };
 picker.value=await api('theme');
 await apply();
 setInterval(()=>{if(picker.value==='system'&&!picker.disabled)apply().catch(()=>{})},2000);
 picker.addEventListener('change',async()=>{
   picker.disabled=true;
   try{
     picker.value=await api('theme',{value:picker.value});
     await apply();
   }catch(error){
     picker.value=await api('theme');
     await apply();
     fail(error);
   }finally{picker.disabled=false}
 });
}
window.addEventListener('pywebviewready',()=>loadTheme().catch(fail));
