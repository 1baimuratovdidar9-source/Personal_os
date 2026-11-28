const $=s=>document.querySelector(s);
const statusNames={pending:'Ожидает',in_progress:'В процессе',completed:'Завершена',archived:'Архив'};
const priorities=['','Низкий','Обычный','Высокий'];
const widgetsNames={stats:'Сводка задач',focus:'В фокусе',system:'Система',goals:'Цели',notes:'Быстрые заметки',agenda:'Ближайшее расписание',time:'Учёт времени'};
const defaults=()=>['stats','focus','goals','notes','agenda','time','system'].map(id=>({id,visible:true,size:'normal'}));
let reportWeekStart=null;
let page='dashboard',offset=0,editing=null,editGoal=null,editNote=null,preferences={theme:'dark',timezone:'Asia/Almaty'},widgets=defaults(),goalCache=[],revision=0,editEvent=null,proposedBlocks=[],activeTimerCache=null,serverClockOffsetMs=0;
const api=async(path,method='GET',body)=>{const r=await fetch(path,{method,headers:method==='GET'?{}:{'Content-Type':'application/json','X-Personal-OS':'local-ui'},body:body===undefined?undefined:JSON.stringify(body)});const data=await r.json();if(r.status===401&&authEnabled&&data.detail==='Требуется вход')showLogin();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'Проверьте введённые данные');return data};
let authEnabled=false;
function showLogin(){if($('#vault-view-dialog')?.open)closeVaultDialog();document.body.classList.remove('auth-booting');document.body.classList.add('auth-locked');$('#auth-gate').hidden=false;$('#logout').hidden=true;$('#auth-password').focus()}
function showWorkspace(){document.body.classList.remove('auth-booting','auth-locked');$('#auth-gate').hidden=true;$('#logout').hidden=!authEnabled;$('#auth-settings-status').textContent=authEnabled?'Вход по паролю включён · сеанс до 8 часов':'Вход по паролю отключён'}
async function initializeWorkspace(){preferences=await api('/api/v1/settings');applyPrefs();await refresh();if(location.hash==='#integrations'){location.hash='';document.querySelector('nav button[data-page="integrations"]')?.click()}}
async function bootstrapAuth(){try{const auth=await api('/api/v1/auth/status');authEnabled=auth.enabled;if(auth.enabled&&!auth.authenticated){showLogin();return}showWorkspace();await initializeWorkspace()}catch(e){document.body.classList.remove('auth-booting');showError(e)}}
$('#auth-form').onsubmit=async e=>{e.preventDefault();const button=e.currentTarget.querySelector('button');button.disabled=true;$('#auth-error').hidden=true;try{await api('/api/v1/auth/login','POST',{password:$('#auth-password').value});$('#auth-password').value='';showWorkspace();await initializeWorkspace()}catch(err){showLogin();$('#auth-error').textContent=err.message;$('#auth-error').hidden=false}finally{button.disabled=false}};
$('#logout').onclick=async()=>{try{await api('/api/v1/auth/logout','POST');$('#auth-password').value='';showLogin()}catch(e){showError(e)}};

function showError(err,where='#error'){const e=$(where);e.hidden=false;e.textContent=err.message||'Не удалось выполнить операцию'}
function notice(t){$('#notice').textContent=t;$('#notice').hidden=false}
function make(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n}
function btn(text,fn,refreshAfter=true){const b=make('button',text);b.type='button';b.onclick=async()=>{b.disabled=true;try{await fn();if(refreshAfter)await refresh()}catch(e){showError(e)}finally{b.disabled=false}};return b}
async function deleteTask(task){
  if(!confirm(`Удалить задачу «${task.title}» навсегда? Связанные блоки планирования будут удалены. Это действие нельзя отменить без резервной копии.`))return false;
  await api(`/api/v1/tasks/${task.id}`,'DELETE');
  if($('#editor').open)$('#editor').close();
  editing=null;
  await refresh();notice('Задача удалена.');return true;
}
function draw(container,tasks){container.replaceChildren();if(!tasks.length){container.append(make('p','Задач пока нет. Добавьте новую или измените фильтр.','empty'));return}for(const t of tasks){const row=make('div',undefined,'task');const d=make('div',undefined,'details');d.append(make('b',t.title,t.status==='completed'?'done':''));const g=goalCache.find(g=>g.id===t.goal_id);d.append(make('small',`${statusNames[t.status]} · ${priorities[t.priority]}${t.due_date?' · '+t.due_date:''}${g?' · '+g.title:''} · ${t.estimated_minutes||30} мин${t.manual_priority?' · Приоритет закреплён':''}`));row.append(d);
  if(t.status==='archived')row.append(btn('Восстановить',()=>api(`/api/v1/tasks/${t.id}/restore`,'POST')));
  else row.append(btn(t.status==='completed'?'Вернуть':'Готово',()=>api(`/api/v1/tasks/${t.id}`,'PATCH',{status:t.status==='completed'?'pending':'completed'})));
  row.append(btn('Правка',()=>openEditor(t),false));
  if(t.status!=='archived')row.append(btn('Архив',()=>api(`/api/v1/tasks/${t.id}/archive`,'POST')));
  const remove=btn('Удалить',()=>deleteTask(t),false);remove.classList.add('danger');row.append(remove);
  container.append(row);
}}
async function deleteGoal(goal){
  if(!confirm(`Удалить цель «${goal.title}» навсегда? Связанные задачи сохранятся без этой цели. Действие нельзя отменить без резервной копии.`))return false;
  const result=await api(`/api/v1/goals/${goal.id}`,'DELETE');
  if($('#goal-editor').open)$('#goal-editor').close();editGoal=null;
  await refresh();notice('Цель удалена. Задач без привязки к цели: '+result.unlinked_tasks);return true;
}
function drawGoals(container,goals,preview=false){container.replaceChildren();if(!goals.length){container.append(make('p','Целей пока нет.','empty'));return}for(const g of goals){const row=make('div',undefined,'goal-row'),d=make('div');d.append(make('b',g.title));d.append(make('small',`${g.progress_mode==='tasks'?`${g.completed_tasks}/${g.task_count} задач`:`${g.current_value} / ${g.target_value} ${g.unit}`} · ${g.progress===null?'Нет данных':g.progress+'%'}${g.target_date?' · '+g.target_date:''}${g.status==='archived'?' · Архив':''}`));if(g.progress!==null){const p=make('progress');p.max=100;p.value=g.progress;p.setAttribute('aria-label','Прогресс: '+g.title);d.append(p)}if(!preview&&g.description)d.append(make('p',g.description));row.append(d);if(!preview){row.append(btn('Правка',()=>openGoal(g),false));if(g.status==='archived')row.append(btn('Восстановить',()=>api(`/api/v1/goals/${g.id}/restore`,'POST')));else row.append(btn('Архив',()=>api(`/api/v1/goals/${g.id}/archive`,'POST')));const remove=btn('Удалить',()=>deleteGoal(g),false);remove.classList.add('danger');row.append(remove)}container.append(row)}}
function drawNotes(container,notes,preview=false){container.replaceChildren();if(!notes.length){container.append(make('p','Заметок пока нет.','empty'));return}for(const n of notes){const row=make('div',undefined,'note-row'),d=make('div');d.append(make('b',n.title));if(n.body)d.append(make('p',preview?n.body.slice(0,160)+(n.body.length>160?'…':''):n.body));row.append(d);row.append(btn('Открыть',()=>openNote(n),false));if(!preview)row.append(btn('Удалить',async()=>{if(confirm('Удалить заметку «'+n.title+'»?'))await api('/api/v1/notes/'+n.id,'DELETE')}));container.append(row)}}
function applyPrefs(){document.documentElement.dataset.theme=preferences.theme;$('#date').textContent=new Intl.DateTimeFormat('ru-RU',{dateStyle:'long',timeZone:preferences.timezone}).format(new Date());$('#themequick').textContent=preferences.theme==='light'?'Тёмная тема':preferences.theme==='dark'?'Светлая тема':'Системная тема'}
let dashboardEditing=false;
function widgetHandle(node){
  let tools=node.querySelector(':scope > .widget-controls');
  if(tools)return tools;
  tools=make('div',undefined,'widget-controls');
  const handle=make('button','↕','widget-move');handle.type='button';handle.draggable=true;
  handle.title='Перетащить виджет';handle.setAttribute('aria-label','Переместить '+widgetsNames[node.dataset.widget]);
  handle.ondragstart=e=>{e.dataTransfer.setData('text/plain',node.dataset.widget);e.dataTransfer.effectAllowed='move';node.classList.add('dragging')};
  handle.ondragend=()=>node.classList.remove('dragging');
  const resize=make('button','⇔','widget-resize');resize.type='button';resize.title='Изменить ширину';
  resize.setAttribute('aria-label','Переключить ширину '+widgetsNames[node.dataset.widget]);
  resize.onclick=()=>{const w=widgets.find(w=>w.id===node.dataset.widget);w.size=w.size==='wide'?'normal':'wide';applyWidgets()};
  const hide=make('button','×','widget-hide');hide.type='button';hide.title='Скрыть виджет';
  hide.onclick=()=>{const w=widgets.find(w=>w.id===node.dataset.widget);w.visible=false;applyWidgets()};
  tools.append(handle,resize,hide);node.prepend(tools);
  node.ondragover=e=>{if(!dashboardEditing)return;e.preventDefault();node.classList.add('drop-target')};
  node.ondragleave=()=>node.classList.remove('drop-target');
  node.ondrop=e=>{
    if(!dashboardEditing)return;e.preventDefault();node.classList.remove('drop-target');
    const source=e.dataTransfer.getData('text/plain'),destination=node.dataset.widget;
    const from=widgets.findIndex(w=>w.id===source),to=widgets.findIndex(w=>w.id===destination);
    if(from<0||to<0||from===to)return;
    const [item]=widgets.splice(from,1);widgets.splice(to,0,item);applyWidgets();
  };
  return tools;
}
function applyWidgets(){
  for(const w of widgets){
    const node=document.querySelector(`[data-widget="${w.id}"]`);
    if(!node)continue;
    widgetHandle(node);node.hidden=!w.visible;
    node.classList.toggle('widget-wide',w.size==='wide'||w.id==='stats');
    node.classList.toggle('widget-editing',dashboardEditing);
    $('#widgets').append(node);
  }
}
function setDashboardEditing(state){
  dashboardEditing=state;$('#editdashboard').hidden=state;$('#savedashboard').hidden=!state;$('#canceldashboard').hidden=!state;
  $('#widgets').classList.toggle('editing-layout',state);applyWidgets();
}
function renderWidgetSettings(){
  const c=$('#widgetlist');c.replaceChildren();widgets.forEach((w,i)=>{
    const row=make('div',undefined,'widget-row'),l=make('label'),check=make('input');
    check.type='checkbox';check.checked=w.visible;check.onchange=()=>{w.visible=check.checked};
    l.append(check,document.createTextNode(widgetsNames[w.id]));row.append(l);
    const size=make('select');size.setAttribute('aria-label','Ширина '+widgetsNames[w.id]);
    size.append(new Option('Обычная','normal'),new Option('Широкая','wide'));size.value=w.size||'normal';
    size.onchange=()=>{w.size=size.value};if(w.id==='stats')size.disabled=true;
    row.append(size);
    for(const delta of [-1,1]){
      const b=btn(delta===-1?'↑':'↓',()=>{[widgets[i],widgets[i+delta]]=[widgets[i+delta],widgets[i]];renderWidgetSettings()},false);
      b.disabled=i+delta<0||i+delta>=widgets.length;
      b.setAttribute('aria-label',widgetsNames[w.id]+(delta===-1?' выше':' ниже'));row.append(b);
    }
    c.append(row)
  })
}
async function showBackups(){
  const items=await api('/api/v1/backups');const c=$('#backuplist');c.replaceChildren();
  if(!items.length)c.append(make('p','Копий пока нет.','empty'));
  for(const b of items){
    const row=make('div',undefined,'backup-row'),a=make('a',b.name);
    a.href='/api/v1/backups/'+encodeURIComponent(b.name);a.download=b.name;
    const check=make('button','Проверить');check.type='button';
    check.onclick=()=>verifyBackup(b.name,!!b.encrypted,check);
    row.append(a,make('span',b.encrypted?'Зашифрована':'Без шифрования','backup-kind'),make('small',Math.ceil(b.size/1024)+' КБ'),check);
    c.append(row);
  }
}
let pendingBackupVerification=null;
async function verifyBackup(name,encrypted,button){
  if(encrypted){
    pendingBackupVerification=name;
    $('#backup-verify-name').textContent=name;
    $('#backup-verify-error').hidden=true;
    $('#backup-verify-form').reset();
    $('#backup-verify-dialog').showModal();
    return;
  }
  button.disabled=true;
  try{
    const result=await api('/api/v1/backups/verify','POST',{name});
    $('#backup-verify-status').textContent=`${name}: целостность подтверждена (схема ${result.schema}).`;
  }catch(e){$('#backup-verify-status').textContent=`${name}: проверка не пройдена. ${e.message}`}
  finally{button.disabled=false}
}
$('#backup-verify-cancel').onclick=()=>{pendingBackupVerification=null;$('#backup-verify-form').reset();$('#backup-verify-dialog').close()};
$('#backup-verify-form').onsubmit=async e=>{
  e.preventDefault();
  if(!pendingBackupVerification)return;
  const name=pendingBackupVerification,form=e.currentTarget;
  const secret=form.elements.password.value;
  const b=form.querySelector('button[type=submit]');b.disabled=true;
  try{
    const r=await api('/api/v1/backups/verify','POST',{name,password:secret});
    $('#backup-verify-status').textContent=`${name}: целостность подтверждена (схема ${r.schema}).`;
    pendingBackupVerification=null;form.reset();$('#backup-verify-dialog').close();
  }catch(error){$('#backup-verify-error').textContent='Проверка не прошла: пароль неверен или файл повреждён.';$('#backup-verify-error').hidden=false}
  finally{form.elements.password.value='';b.disabled=false}
};
async function refresh(){
  const r=++revision,p=page;$('#error').hidden=true;
  try{
    if(p==='dashboard'){
      const [d,h,g,n,w,ev,report]=await Promise.all([
        api('/api/v1/dashboard'),api('/health'),api('/api/v1/goals?status=all'),
        api('/api/v1/notes'),api('/api/v1/dashboard/widgets'),api('/api/v1/calendar?'+new URLSearchParams({from_at:new Date().toISOString(),limit:50})),
        api('/api/v1/time/report/summary?day='+todayStr())]);
      if(r!==revision)return;
      goalCache=g;widgets=w.widgets;applyWidgets();
      for(const k of ['pending','in_progress','completed'])$('#'+k).textContent=d.counts[k]||0;
      loadBriefing().catch(showError);loadStudySuggestions().catch(showError);loadWorkspaceSelect().catch(showError);
      draw($('#focus'),d.tasks);drawGoals($('#goalpreview'),g.filter(x=>x.status==='active').slice(0,4),true);
      drawNotes($('#notepreview'),n.slice(0,3),true);$('#health').textContent=h.status==='ok'?'Работает':'Ошибка';
      drawAgenda($('#agendapreview'),ev.filter(x=>new Date(x.end_at)>=new Date()).slice(0,4));
      $('#timepreview').replaceChildren(make('h2',secs(report.tracked_seconds)),make('p','Учебные сессии: '+secs(report.categories.study),'muted'));
    }else if(p==='tasks'){
      const q=new URLSearchParams({status:$('#filter').value,q:$('#search').value,offset,limit:21});
      const [data,g]=await Promise.all([api('/api/v1/tasks?'+q),api('/api/v1/goals?status=all')]);
      if(r!==revision)return;goalCache=g;$('#prev').disabled=offset===0;$('#next').disabled=data.length<=20;
      $('#pagecount').textContent='Страница '+(offset/20+1);draw($('#tasklist'),data.slice(0,20));
    }else if(p==='goals'){
      const g=await api('/api/v1/goals?status='+$('#goalfilter').value);if(r===revision)drawGoals($('#goallist'),g);
    }else if(p==='vault'){await loadVault();}
    else if(p==='notes'){
      const n=await api('/api/v1/notes?'+new URLSearchParams({q:$('#notesearch').value}));if(r===revision)drawNotes($('#notelist'),n);
    }else if(p==='calendar'){await loadCalendar();}
    else if(p==='planning'){await loadPlanning();}
    else if(p==='priorities'){await loadPriorities();}
    else if(p==='time'){await loadTime();}
    else if(p==='education'){await loadEducation();}
    else if(p==='knowledge'){await loadKnowledge();}
    else if(p==='flashcards'){await loadFlashcards();}
    else if(p==='projects'){await loadProjects();}
    else if(p==='habits'){await loadHabits();}
    else if(p==='finance'){await loadFinance();}
    else if(p==='automation'){await loadAutomation();}
    else if(p==='assistant'){await loadAssistant();}
    else if(p==='integrations'){await loadIntegrations();}
    else if(p==='reports'){await loadReports();}
    else if(p==='settings'){
      const [pref,w]=await Promise.all([api('/api/v1/settings'),api('/api/v1/dashboard/widgets')]);
      if(r!==revision)return;preferences=pref;widgets=w.widgets;applyPrefs();
      for(const k of ['theme','timezone'])$('#pref-form').elements[k].value=pref[k];renderWidgetSettings();await showBackups();
    }
  }catch(e){if(r===revision)showError(e)}
}

async function openEditor(t=null){goalCache=await api('/api/v1/goals?status=all');editing=t;const f=$('#taskform');f.reset();$('#formerror').hidden=true;$('#formtitle').textContent=t?'Редактирование задачи':'Новая задача';$('#statuslabel').hidden=!t||t.status==='archived';$('#task-delete').hidden=!t;f.querySelector('button[type=submit]').textContent=t?'Сохранить изменения':'Создать задачу';const sel=f.elements.goal_id;sel.replaceChildren(new Option('Без цели',''));for(const g of goalCache.filter(g=>g.status==='active'||g.id===t?.goal_id))sel.append(new Option(g.title+(g.status==='archived'?' (архив)':''),g.id));for(const k of ['title','description','priority','due_date','status','goal_id','estimated_minutes','weakness_score','dependency_score'])f.elements[k].value=t?(t[k]??''):({title:'',description:'',priority:'2',due_date:'',status:'pending',goal_id:'',estimated_minutes:'30',weakness_score:'',dependency_score:''}[k]);f.elements.manual_priority.checked=!!t?.manual_priority;$('#editor').showModal();f.elements.title.focus()}
function openGoal(g=null){editGoal=g;const f=$('#goalform');f.reset();$('#goalerror').hidden=true;$('#goal-delete').hidden=!g;$('#goalformtitle').textContent=g?'Редактирование цели':'Новая цель';for(const [k,v] of Object.entries({title:'',description:'',target_date:'',progress_mode:'manual',current_value:0,target_value:100,unit:'%'}))f.elements[k].value=g?(g[k]??''):v;toggleManual();$('#goal-editor').showModal();f.elements.title.focus()}
function toggleManual(){const visible=$('#goalform').elements.progress_mode.value==='manual';$('#manual-fields').hidden=!visible;for(const k of ['current_value','target_value','unit'])$('#goalform').elements[k].disabled=!visible}
function openNote(n=null){editNote=n;const f=$('#noteform');f.reset();$('#noteerror').hidden=true;$('#noteformtitle').textContent=n?'Редактирование заметки':'Новая заметка';f.elements.title.value=n?.title??'';f.elements.body.value=n?.body??'';$('#note-editor').showModal();f.elements.title.focus()}
async function saveForm(e,path,id,body,dialog,error){e.preventDefault();const button=e.currentTarget.querySelector('[type=submit],button.primary');button.disabled=true;try{await api(path+(id?'/'+id:''),id?'PATCH':'POST',body);$(dialog).close();await refresh()}catch(err){showError(err,error)}finally{button.disabled=false}}
$('#taskform').onsubmit=e=>{const f=e.currentTarget.elements,b={title:f.title.value,description:f.description.value,priority:Number(f.priority.value),due_date:f.due_date.value||null,goal_id:f.goal_id.value||null,estimated_minutes:Number(f.estimated_minutes.value),manual_priority:f.manual_priority.checked,weakness_score:f.weakness_score.value===''?null:Number(f.weakness_score.value),dependency_score:f.dependency_score.value===''?null:Number(f.dependency_score.value)};if(editing&&editing.status!=='archived')b.status=f.status.value;return saveForm(e,'/api/v1/tasks',editing?.id,b,'#editor','#formerror')};
$('#goal-delete').onclick=async()=>{if(editGoal)try{await deleteGoal(editGoal)}catch(e){showError(e,'#goalerror')}};
$('#goalform').elements.progress_mode.onchange=toggleManual;
$('#goalform').onsubmit=e=>{const f=e.currentTarget.elements,b={title:f.title.value,description:f.description.value,target_date:f.target_date.value||null,progress_mode:f.progress_mode.value};if(b.progress_mode==='manual')Object.assign(b,{current_value:Number(f.current_value.value),target_value:Number(f.target_value.value),unit:f.unit.value});return saveForm(e,'/api/v1/goals',editGoal?.id,b,'#goal-editor','#goalerror')};
$('#noteform').onsubmit=e=>{const f=e.currentTarget.elements;return saveForm(e,'/api/v1/notes',editNote?.id,{title:f.title.value,body:f.body.value},'#note-editor','#noteerror')};
$('#new').onclick=async()=>{try{if(page==='goals')openGoal();else if(page==='notes')openNote();else if(page==='calendar')openEvent();else if(page==='planning')await requestPlan();else if(page==='time')await openManual();else if(page==='education')openTrack();else if(page==='knowledge')await openKB();else if(page==='flashcards')await openDeck();else await openEditor()}catch(e){showError(e)}};
$('#cancel').onclick=()=>$('#editor').close();$('#task-delete').onclick=async()=>{if(!editing)return;const button=$('#task-delete');button.disabled=true;try{await deleteTask(editing)}catch(err){showError(err,'#formerror')}finally{button.disabled=false}};for(const b of document.querySelectorAll('.close-dialog'))b.onclick=()=>b.closest('dialog').close();
const subtitles={dashboard:'Управление задачами и локальными данными',tasks:'Задачи, приоритеты и дедлайны',goals:'Цели и измеримый прогресс',notes:'Быстрый захват мыслей и идей',vault:'Зашифрованные приватные заметки',education:'Экзамены, предметы и динамика результатов',knowledge:'Markdown, папки, теги и связи',flashcards:'Интервальные повторения и колоды',calendar:'Фиксированные события и задачи',planning:'План без конфликтов и автоматических переносов',priorities:'Настраиваемые веса и объяснения',time:'Таймер, ручной учёт и мониторинг приложений',projects:'Kanban, этапы и задачи проектов',habits:'Ручной учёт и автоподтверждение по таймеру',finance:'Счета, операции, бюджет и накопления',automation:'События, условия и локальные действия',assistant:'Локальные рекомендации и опциональная облачная модель',integrations:'Экспорты и подключаемые сервисы',reports:'Недельный обзор результатов и времени',settings:'Оформление, виджеты и резервные копии'};
for(const b of document.querySelectorAll('nav button'))b.onclick=()=>{document.body.classList.remove('menu-open');$('#menu-toggle').setAttribute('aria-expanded','false');if(page==='vault'&&b.dataset.page!=='vault'&&$('#vault-view-dialog').open)closeVaultDialog();if(dashboardEditing&&b.dataset.page!=='dashboard')setDashboardEditing(false);page=b.dataset.page;offset=0;$('#notice').hidden=true;document.querySelectorAll('nav button').forEach(v=>v.classList.toggle('active',v===b));for(const p of Object.keys(subtitles))$('#'+p).hidden=page!==p;$('#title').textContent=b.textContent;$('#subtitle').textContent=subtitles[page];$('#breadcrumb').textContent='Рабочая среда / '+b.textContent;$('#new').hidden=['settings','priorities','projects','habits','finance','automation','assistant','integrations','reports','vault'].includes(page);$('#new').textContent=({goals:'+ Новая цель',notes:'+ Новая заметка',calendar:'+ Событие',planning:'Предложить план',time:'+ Запись времени',education:'+ Предмет',knowledge:'+ Страница',flashcards:'+ Колода'})[page]||'+ Новая задача';refresh()};
$('#filter').onchange=()=>{offset=0;refresh()};let taskSearchTimer=null;$('#search').oninput=()=>{offset=0;clearTimeout(taskSearchTimer);taskSearchTimer=setTimeout(refresh,260)};$('#prev').onclick=()=>{offset=Math.max(0,offset-20);refresh()};$('#next').onclick=()=>{offset+=20;refresh()};$('#goalfilter').onchange=refresh;let notesSearchTimer=null;$('#notesearch').oninput=()=>{clearTimeout(notesSearchTimer);notesSearchTimer=setTimeout(refresh,260)};
$('#pref-form').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements;try{preferences=await api('/api/v1/settings','PATCH',{theme:f.theme.value,timezone:f.timezone.value});applyPrefs();notice('Настройки сохранены.')}catch(err){showError(err)}};
$('#themequick').onclick=async()=>{try{const current=preferences.theme==='system'?(matchMedia('(prefers-color-scheme:light)').matches?'light':'dark'):preferences.theme;preferences=await api('/api/v1/settings','PATCH',{theme:current==='light'?'dark':'light'});applyPrefs();if(page==='settings')$('#pref-form').elements.theme.value=preferences.theme}catch(e){showError(e)}};
$('#resetwidgets').onclick=()=>{widgets=defaults();renderWidgetSettings()};$('#savewidgets').onclick=async()=>{try{widgets=(await api('/api/v1/dashboard/widgets','PUT',{widgets})).widgets;applyWidgets();notice('Расположение сохранено.')}catch(e){showError(e)}};
$('#editdashboard').onclick=()=>setDashboardEditing(true);
$('#canceldashboard').onclick=async()=>{try{widgets=(await api('/api/v1/dashboard/widgets')).widgets;setDashboardEditing(false)}catch(e){showError(e)}};
$('#savedashboard').onclick=async()=>{try{widgets=(await api('/api/v1/dashboard/widgets','PUT',{widgets})).widgets;setDashboardEditing(false);notice('Виджеты сохранены')}catch(e){showError(e)}};

// Personal OS 3.0: command palette combines read-only search and explicit local actions.
let searchRevision=0,searchDelay=null,searchResults=[],selectedCommand=0;
const quickActions=[
 {title:'Создать задачу',label:'Действие · Ctrl+Shift+N',action:'task'},
 {title:'Создать заметку',label:'Действие',action:'note'},
 {title:'Добавить событие',label:'Действие',action:'event'},
 {title:'Открыть календарь',label:'Переход',section:'calendar'},
 {title:'План на неделю',label:'Переход',section:'planning'},
 {title:'Открыть обучение',label:'Переход',section:'education'},
 {title:'Открыть карточки',label:'Переход',section:'flashcards'},
 {title:'Показать отчёты',label:'Переход',section:'reports'},
 {title:'Перейти к проектам',label:'Переход',section:'projects'},
 {title:'Переключить тему',label:'Действие',action:'theme'},
];
function showCommand(){const d=$('#command-dialog');if(!d.open)d.showModal();$('#command-input').focus();$('#command-input').select();updateCommand()}
function drawCommandItems(items){
 searchResults=items;selectedCommand=0;const out=$('#command-results');out.replaceChildren();
 if(!items.length){out.append(make('p','Совпадений нет.','empty'));return}
 items.slice(0,24).forEach((item,i)=>{
  const b=make('button',undefined,'command-item'+(i===0?' selected':''));b.type='button';b.setAttribute('role','option');b.setAttribute('aria-selected',String(i===0));
  b.append(make('span',item.title),make('small',item.label||'Найдено'));
  b.onclick=()=>openCommandResult(item);out.append(b);
 });
}
function selectCommand(i){
 if(!searchResults.length)return;const items=Array.from($('#command-results').querySelectorAll('button.command-item'));
 selectedCommand=(i+items.length)%items.length;
 items.forEach((b,j)=>{b.classList.toggle('selected',j===selectedCommand);b.setAttribute('aria-selected',String(j===selectedCommand))});
 items[selectedCommand]?.scrollIntoView({block:'nearest'});
}
function updateCommand(){
 clearTimeout(searchDelay);const q=$('#command-input').value.trim().toLocaleLowerCase('ru'),r=++searchRevision;
 const actions=quickActions.filter(x=>!q || x.title.toLocaleLowerCase('ru').includes(q) || x.label.toLocaleLowerCase('ru').includes(q));
 if(q.length<2){drawCommandItems(actions);return}
 drawCommandItems(actions);
 searchDelay=setTimeout(async()=>{
  try{const data=await api('/api/v1/search?'+new URLSearchParams({q}));if(r!==searchRevision)return;
   drawCommandItems([...actions,...data.results].slice(0,24));
  }catch(e){if(r===searchRevision && !actions.length)$('#command-results').replaceChildren(make('p',e.message,'muted'))}
 },180);
}
async function openCommandResult(item){
 $('#command-dialog').close();
 if(item.action==='task'){await openEditor();return}
 if(item.action==='note'){openNote();return}
 if(item.action==='event'){document.querySelector('nav button[data-page="calendar"]').click();openEvent();return}
 if(item.action==='theme'){await $('#themequick').click();return}
 if(item.section==='tasks'){$('#filter').value='all';$('#search').value=item.title}
 else if(item.section==='notes'){$('#notesearch').value=item.title}
 else if(item.section==='knowledge'){$('#kbsearch').value=item.title;kbFolderFilter=''}
 else if(item.section==='goals'){$('#goalfilter').value='all'}
 else if(item.section==='projects' && item.id){selectedProject=item.id}
 else if(item.section==='flashcards' && item.deck_id){selectedDeck=item.deck_id;flashShowCount=100;highlightCardFromSearch=item.label==='Карточка'?item.id:null}
 else if(item.section==='calendar' && item.start_at){$('#calday').value=new Date(item.start_at).toLocaleDateString('en-CA')}
 const target=document.querySelector(`nav button[data-page="${item.section}"]`);
 if(target)target.click();
}
$('#quicksearch').onclick=showCommand;
$('#command-input').oninput=updateCommand;
$('#command-input').onkeydown=e=>{
 if(e.key==='ArrowDown'){e.preventDefault();selectCommand(selectedCommand+1)}
 if(e.key==='ArrowUp'){e.preventDefault();selectCommand(selectedCommand-1)}
 if(e.key==='Enter'){e.preventDefault();if(searchResults[selectedCommand])openCommandResult(searchResults[selectedCommand]).catch(showError)}
};
document.addEventListener('keydown',e=>{
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){
  e.preventDefault();if($('#command-dialog').open)$('#command-dialog').close();else showCommand();
 }
 if((e.ctrlKey||e.metaKey)&&e.shiftKey&&e.key.toLowerCase()==='n'&&!document.body.classList.contains('auth-locked')){
  e.preventDefault();openEditor().catch(showError);
 }
 if(e.key==='Escape'&&document.body.classList.contains('menu-open')){
  document.body.classList.remove('menu-open');$('#menu-toggle').setAttribute('aria-expanded','false');
 }
});

$('#backupnew').onclick=async()=>{const b=$('#backupnew');b.disabled=true;try{await api('/api/v1/backups','POST');await showBackups();notice('Незашифрованная копия создана.')}catch(e){showError(e)}finally{b.disabled=false}};
$('#secure-backup-form').onsubmit=async e=>{
  e.preventDefault();const form=e.currentTarget;
  const inputs=form.elements,secret=inputs.namedItem('password').value,confirmation=inputs.namedItem('confirm').value;
  if(secret!==confirmation){showError(new Error('Пароли не совпадают.'));return}
  const button=form.querySelector('button[type=submit]');button.disabled=true;
  try{await api('/api/v1/backups/encrypted','POST',{password:secret});await showBackups();notice('Зашифрованная копия создана. Сохрани файл и запомни пароль.')}
  catch(err){showError(err)}finally{form.reset();button.disabled=false}
};
$('#backuphealth').onclick=async()=>{
  const b=$('#backuphealth');b.disabled=true;
  try{const r=await api('/api/v1/backups/health');$('#backuphealthresult').textContent=(r.healthy?'База целая':'Возможна ошибка базы')+' · Схема: '+(r.schema||'неизвестно')+' · Размер: '+(r.size_bytes===null?'—':Math.ceil(r.size_bytes/1024)+' КБ')+' · Данные на диске не зашифрованы.'}
  catch(e){showError(e)}finally{b.disabled=false}
};

// Beta 7: private file-permission audit, no background changes.
async function runSecurityAudit(){
 const result=await api('/api/v1/security/audit');
 const findings=$('#security-findings');findings.replaceChildren();
 $('#security-status').textContent=result.healthy?'Права файлов в порядке. Проверено: '+result.checked:
   'Обнаружено проблем: '+result.issues.length+' · Проверено: '+result.checked;
 for(const item of result.issues){findings.append(make('p',item.name+': '+item.issue,'muted'))}
 $('#security-repair').hidden=!result.issues.some(item=>item.repairable);
 return result;
}
$('#security-audit').onclick=async()=>{
 const button=$('#security-audit');button.disabled=true;
 try{await runSecurityAudit()}catch(e){showError(e)}finally{button.disabled=false}
};
$('#security-repair').onclick=async()=>{
 if(!confirm('Ограничить доступ к файлам Personal OS только текущим пользователем Linux?'))return;
 const button=$('#security-repair');button.disabled=true;
 try{
  const r=await api('/api/v1/security/repair','POST');
  notice('Исправлены права для '+r.repaired.length+' объектов');
  await runSecurityAudit();
 }catch(e){showError(e)}finally{button.disabled=false}
};

// Beta 7: explicit two-stage CSV task import. No file upload happens at selection.
let taskCsvCandidate=null;
$('#tasks-csv-file').onchange=()=>{
 taskCsvCandidate=null;$('#tasks-csv-apply').hidden=true;
 $('#tasks-csv-status').textContent='Выбери «Проверить CSV».';
 $('#tasks-csv-examples').replaceChildren();
};
$('#tasks-csv-preview').onclick=async()=>{
 const file=$('#tasks-csv-file').files[0]; taskCsvCandidate=null;
 $('#tasks-csv-apply').hidden=true;
 if(!file){$('#tasks-csv-status').textContent='Сначала выбери файл .csv';return}
 if(file.size>512*1024){$('#tasks-csv-status').textContent='Файл больше 512 КБ';return}
 const button=$('#tasks-csv-preview');button.disabled=true;
 try{
  const content=await file.text();
  const result=await api('/api/v1/integrations/tasks/preview','POST',{content});
  taskCsvCandidate=content;
  $('#tasks-csv-status').textContent=`Всего: ${result.total} · новых: ${result.importable} · дубликатов: ${result.duplicates}`;
  const box=$('#tasks-csv-examples');box.replaceChildren();
  for(const entry of result.examples){
   const row=make('div',undefined,'unified-row');
   row.append(make('b',entry.title),make('small',(entry.due_date||'Без срока')+' · '+entry.status));box.append(row);
  }
  $('#tasks-csv-apply').hidden=result.importable===0;
 }catch(e){$('#tasks-csv-status').textContent=e.message}finally{button.disabled=false}
};
$('#tasks-csv-apply').onclick=async()=>{
 if(!taskCsvCandidate||!confirm('Добавить задачи после проверки CSV? Существующие записи не изменятся.'))return;
 const button=$('#tasks-csv-apply');button.disabled=true;
 try{
  const result=await api('/api/v1/integrations/tasks/import','POST',{content:taskCsvCandidate});
  $('#tasks-csv-status').textContent=`Добавлено: ${result.imported} · дубликатов: ${result.duplicates}`;
  taskCsvCandidate=null;button.hidden=true;
  notice('Импорт задач завершён');
 }catch(e){$('#tasks-csv-status').textContent=e.message}finally{button.disabled=false}
};
bootstrapAuth();


// Productivity v0.2: all rendered text is assigned as textContent (not untrusted innerHTML).
const priorityProfiles={balanced:{goals:30,urgency:30,weakness:20,dependencies:10,personal:10},exams:{goals:30,urgency:35,weakness:25,dependencies:5,personal:5},projects:{goals:30,urgency:20,weakness:5,dependencies:25,personal:20}};
const categories={study:'Учёба',projects:'Проекты',rest:'Отдых',other:'Другое'};
function secs(n){n=Math.max(0,Math.round(n||0));return `${Math.floor(n/3600)} ч ${Math.floor(n%3600/60)} мин`}
function formatLocal(iso){return new Intl.DateTimeFormat('ru-RU',{timeZone:preferences.timezone,day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(iso))}
function todayStr(){const parts=new Intl.DateTimeFormat('en-US',{timeZone:preferences.timezone,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());const part=t=>parts.find(p=>p.type===t).value;return `${part('year')}-${part('month')}-${part('day')}`}
function shiftDate(iso,delta){const d=new Date(iso+'T12:00:00');d.setDate(d.getDate()+delta);return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`}
function localInput(iso){const d=new Date(iso),pad=n=>String(n).padStart(2,'0');return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`}
function toUTC(input){return new Date(input).toISOString()}
function drawAgenda(container,items){container.replaceChildren();if(!items.length){container.append(make('p','Нет ближайших событий.','empty'));return}for(const e of items){const row=make('div',undefined,'event-row'),d=make('div');d.append(make('b',e.title),make('small',`${formatLocal(e.start_at)} – ${formatLocal(e.end_at)}`));row.append(d);container.append(row)}}
function calRange(day,view){
 const d=new Date(day+'T12:00:00');
 if(view==='day')return {start:day,end:shiftDate(day,1),dates:[day]};
 let start=day,end;
 if(view==='week')start=shiftDate(day,-((d.getDay()+6)%7));
 else start=`${day.slice(0,7)}-01`;
 if(view==='week')end=shiftDate(start,7);
 else {const next=new Date(start+'T12:00:00');next.setMonth(next.getMonth()+1);end=`${next.getFullYear()}-${String(next.getMonth()+1).padStart(2,'0')}-01`}
 let first=start;
 if(view==='month'){const z=new Date(start+'T12:00:00');first=shiftDate(start,-((z.getDay()+6)%7))}
 const dates=[];for(let x=first,steps=0;steps<42 && (view!=='week'||steps<7);x=shiftDate(x,1),steps++){
  if(view==='month'&&steps>=28&&x>=end && new Date(x+'T12:00:00').getDay()===1)break;
  dates.push(x);
 }
 return {start,end,dates};
}
function renderCalendarGrid(range,view,day,items){
 const root=$('#calendar-grid');root.replaceChildren();root.hidden=view==='day';if(view==='day')return;
 for(const name of ['Пн','Вт','Ср','Чт','Пт','Сб','Вс'])root.append(make('span',name,'calendar-weekday'));
 for(const date of range.dates){
  const hits=items.filter(x=>formatDay(x.start_at)<=date&&formatDay(x.end_at)>=date);
  const b=make('button',undefined,'calendar-day'+(date===day?' selected':'')+(view==='month'&&date.slice(0,7)!==day.slice(0,7)?' outside':'')+(hits.length?' has-events':''));
  b.type='button';b.append(make('b',String(Number(date.slice(-2)))));
  if(hits.length)b.append(make('small',hits.length+' событ.'));
  b.title=date+': '+hits.slice(0,5).map(x=>x.title).join('; ');
  b.setAttribute('aria-label',b.title);b.onclick=()=>{$('#calday').value=date;refresh()};root.append(b);
 }
}
async function loadCalendar(){
 const day=$('#calday').value||todayStr();$('#calday').value=day;
 const view=$('#calview').value,range=calRange(day,view);
 // A single bounded query for the visible date range; no per-day API fan-out.
 const from=toUTC(shiftDate(range.dates[0],-1)+'T00:00'),to=toUTC(shiftDate(range.dates.at(-1),2)+'T00:00');
 const [events,blocks]=await Promise.all([
  api('/api/v1/calendar?'+new URLSearchParams({from_at:from,to_at:to,limit:500})),
  api('/api/v1/planning/blocks?'+new URLSearchParams({from_at:from,to_at:to}))
 ]);
 const items=[...events.map(x=>({...x,kind:'event'})),...blocks.map(x=>({...x,kind:'block',title:x.task_title}))]
  .sort((a,b)=>a.start_at.localeCompare(b.start_at));
 renderCalendarGrid(range,view,day,items);
 const current=items.filter(x=>formatDay(x.start_at)<=day && formatDay(x.end_at)>=day);
 const c=$('#calitems');c.replaceChildren();
 if(!current.length){c.append(make('p','На выбранный день событий нет.','empty'));return}
 for(const item of current){
  const row=make('div',undefined,'event-row'),d=make('div');
  d.append(make('b',item.title),make('small',`${formatLocal(item.start_at)} – ${formatLocal(item.end_at)}`));
  row.append(d,make('span',item.kind==='event'?'Фиксировано':'Задача','tag'));
  if(item.kind==='event')row.append(btn('Правка',()=>openEvent(item),false),btn('Удалить',async()=>{if(confirm('Удалить событие?'))await api('/api/v1/calendar/'+item.id,'DELETE')}));
  else row.append(btn('Убрать из плана',()=>api('/api/v1/planning/blocks/'+item.id,'DELETE')));
  c.append(row);
 }
}
function formatDay(iso){const parts=new Intl.DateTimeFormat('en-US',{year:'numeric',month:'2-digit',day:'2-digit',timeZone:preferences.timezone}).formatToParts(new Date(iso));const get=k=>parts.find(v=>v.type===k).value;return `${get('year')}-${get('month')}-${get('day')}`}
function openEvent(ev=null){editEvent=ev;const f=$('#eventform');f.reset();$('#eventerror').hidden=true;$('#eventformtitle').textContent=ev?'Редактировать событие':'Новое событие';f.elements.title.value=ev?.title||'';f.elements.description.value=ev?.description||'';const day=$('#calday').value||todayStr();f.elements.start_at.value=ev?localInput(ev.start_at):day+'T15:00';f.elements.end_at.value=ev?localInput(ev.end_at):day+'T16:00';$('#event-editor').showModal();f.elements.title.focus()}
$('#eventform').onsubmit=e=>{const f=e.currentTarget.elements;return saveForm(e,'/api/v1/calendar',editEvent?.id,{title:f.title.value,description:f.description.value,start_at:toUTC(f.start_at.value),end_at:toUTC(f.end_at.value)},'#event-editor','#eventerror')};
function moveCalendar(delta){
 const view=$('#calview').value,day=$('#calday').value||todayStr();
 if(view==='month'){const d=new Date(day.slice(0,7)+'-01T12:00:00');d.setMonth(d.getMonth()+delta);$('#calday').value=`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-01`}
 else $('#calday').value=shiftDate(day,delta*(view==='week'?7:1));refresh();
}
$('#calprev').onclick=()=>moveCalendar(-1);$('#calnext').onclick=()=>moveCalendar(1);$('#caltoday').onclick=()=>{$('#calday').value=todayStr();refresh()};$('#calday').onchange=refresh;$('#calview').onchange=refresh;
let editingPlanBlock=null;
async function renderSavedPlan(){
 const selected=$('#planform').elements.day.value||todayStr();
 const scope=$('#plan-scope').value;
 const qs=new URLSearchParams(scope==='week'?{week_start:selected}:{day:selected});
 const blocks=await api('/api/v1/planning/blocks?'+qs);
 const root=$('#plan-saved-list');root.replaceChildren();
 $('#plan-clear').hidden=!blocks.length;
 $('#plan-clear').textContent=scope==='week'?'Убрать план на неделю':'Убрать план на день';
 if(!blocks.length){root.append(make('p','В этом периоде нет подтверждённых блоков.','empty'));return}
 for(const item of blocks){
  const row=make('div',undefined,'event-row'),detail=make('div');
  detail.append(make('b',item.task_title),make('small',`${formatLocal(item.start_at)} – ${formatLocal(item.end_at)}`));
  row.append(detail,btn('Изменить',()=>openPlanBlockEditor(item),false));
  const remove=btn('Убрать',()=>removePlanBlock(item),false);remove.classList.add('danger');row.append(remove);root.append(row);
 }
}
async function openPlanBlockEditor(block){
 editingPlanBlock=block;
 const f=$('#plan-block-form');f.reset();$('#plan-block-error').hidden=true;
 const tasks=await api('/api/v1/tasks?status=active&limit=200');
 f.elements.task_id.replaceChildren();
 if(!tasks.some(t=>t.id===block.task_id))f.elements.task_id.add(new Option(block.task_title+' (текущая задача)',block.task_id));
 for(const t of tasks)f.elements.task_id.add(new Option(t.title,t.id));
 f.elements.task_id.value=block.task_id;
 f.elements.start_at.value=localInput(block.start_at);f.elements.end_at.value=localInput(block.end_at);
 $('#plan-block-editor').showModal();
}
async function removePlanBlock(block){
 if(!confirm(`Убрать «${block.task_title}» из плана? Сама задача сохранится.`))return false;
 await api('/api/v1/planning/blocks/'+block.id,'DELETE');
 if($('#plan-block-editor').open)$('#plan-block-editor').close();editingPlanBlock=null;
 await refresh();notice('Блок убран из плана.');return true;
}
async function loadPlanning(){
 if(!$('#planform').elements.day.value)$('#planform').elements.day.value=todayStr();
 await renderSavedPlan();
}
$('#plan-scope').onchange=()=>renderSavedPlan().catch(showError);
$('#plan-reload').onclick=()=>renderSavedPlan().catch(showError);
$('#plan-clear').onclick=async()=>{
 const scope=$('#plan-scope').value,day=$('#planform').elements.day.value||todayStr();
 if(!confirm(`Убрать ВСЕ блоки ${scope==='week'?'недели':'дня'} из плана? Задачи и события календаря не удалятся.`))return;
 const b=$('#plan-clear');b.disabled=true;
 try{const result=await api('/api/v1/planning/blocks?'+new URLSearchParams({day,scope}),'DELETE');await refresh();notice('Убрано блоков: '+result.deleted)}catch(err){showError(err)}finally{b.disabled=false}
};
$('#plan-block-form').onsubmit=async e=>{
 e.preventDefault();if(!editingPlanBlock)return;
 const f=e.currentTarget.elements,button=e.currentTarget.querySelector('button[type=submit]');button.disabled=true;
 try{
  await api('/api/v1/planning/blocks/'+editingPlanBlock.id,'PATCH',{
   task_id:f.task_id.value,start_at:toUTC(f.start_at.value),end_at:toUTC(f.end_at.value)});
  $('#plan-block-editor').close();editingPlanBlock=null;await refresh();notice('План обновлён.')
 }catch(err){showError(err,'#plan-block-error')}finally{button.disabled=false}
};
$('#plan-block-delete').onclick=async()=>{if(editingPlanBlock)try{await removePlanBlock(editingPlanBlock)}catch(e){showError(e,'#plan-block-error')}};
async function requestPlan(){const f=$('#planform').elements;const params=new URLSearchParams({day:f.day.value||todayStr(),start:f.start.value,end:f.end.value});const result=await api('/api/v1/planning/propose?'+params);proposedBlocks=result.blocks;const c=$('#planpreview');c.replaceChildren();
 c.append(make('h2','Предложение на '+result.date));if(!result.blocks.length)c.append(make('p','Нет задач, которые помещаются в выбранный интервал.','empty'));
 for(const b of result.blocks){const row=make('div',undefined,'event-row'),d=make('div');d.append(make('b',b.title),make('small',`${formatLocal(b.start_at)} – ${formatLocal(b.end_at)} · Оценка ${b.score}/100`));row.append(d);c.append(row)}
 if(result.skipped.length)c.append(make('p',`Не включено задач: ${result.skipped.length}. ${result.skipped.slice(0,3).map(x=>x.title+': '+x.reason).join('; ')}`,'muted'));
 c.append(make('p','Предложение не изменяет календарь до подтверждения.','muted'));$('#acceptplan').disabled=!result.blocks.length;
}
for(const input of document.querySelectorAll('#planform input'))input.addEventListener('change',()=>{proposedBlocks=[];$('#acceptplan').disabled=true;$('#planpreview').replaceChildren();if(input.name==='day')renderSavedPlan().catch(showError)});
$('#planform').onsubmit=async e=>{e.preventDefault();try{await requestPlan()}catch(err){showError(err)}};
$('#acceptplan').onclick=async()=>{if(!proposedBlocks.length)return;const button=$('#acceptplan');button.disabled=true;try{await api('/api/v1/planning/accept','POST',{blocks:proposedBlocks.map(({task_id,start_at,end_at})=>({task_id,start_at,end_at}))});proposedBlocks=[];$('#planpreview').replaceChildren(make('p','План сохранён. Проверь его в календаре.'));notice('План принят.');await renderSavedPlan()}catch(e){showError(e)}finally{button.disabled=!proposedBlocks.length}};
async function loadPriorities(){const result=await api('/api/v1/priorities');const f=$('#priorityform').elements;f.profile.value=result.config.profile;for(const [k,v] of Object.entries(result.config.weights))f[k].value=v;updateWeightSum();const c=$('#prioritylist');c.replaceChildren();if(!result.items.length)c.append(make('p','Нет активных задач.','empty'));
 for(const s of result.items){const row=make('div',undefined,'priority-row'),d=make('div');d.append(make('b',s.title),make('small',s.explanation));row.append(d,make('span',s.score+'/100','score'));c.append(row)}
}
function updateWeightSum(){const f=$('#priorityform').elements;const total=Object.keys(priorityProfiles.balanced).reduce((a,k)=>a+Number(f[k].value||0),0);$('#prioritysum').textContent=`Сумма весов: ${total}%`}
$('#priorityform').elements.profile.onchange=e=>{const v=e.target.value;if(priorityProfiles[v])for(const [k,n] of Object.entries(priorityProfiles[v]))e.currentTarget.form.elements[k].value=n;updateWeightSum()};
for(const name of Object.keys(priorityProfiles.balanced))$('#priorityform').elements[name].oninput=()=>{$('#priorityform').elements.profile.value='custom';updateWeightSum()};
$('#priorityform').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements,weights={};for(const k of Object.keys(priorityProfiles.balanced))weights[k]=Number(f[k].value);try{await api('/api/v1/priorities/config','PUT',{profile:f.profile.value,weights});notice('Приоритеты сохранены.');refresh()}catch(err){showError(err)}};
async function listTaskOptions(select){const items=await api('/api/v1/tasks?status=active&limit=200');select.replaceChildren(new Option('Без задачи',''));for(const t of items.filter(t=>t.status!=='completed'))select.append(new Option(t.title,t.id))}
async function loadTime(){let [sessions,active,report]=await Promise.all([api('/api/v1/time'),api('/api/v1/time/status'),api('/api/v1/time/report/summary?day='+todayStr())]);serverClockOffsetMs=Date.parse(active.server_now)-Date.now();activeTimerCache=active.active;active=active.active;
 await listTaskOptions($('#timertask'));$('#timertask').value=active?.task_id||'';$('#timertask').disabled=!!active;$('#timercategory').disabled=!!active;if(active)$('#timercategory').value=active.category;
 $('#timestart').disabled=!!active;$('#timepause').disabled=!active||active.status!=='running';$('#timeresume').disabled=!active||active.status!=='paused';$('#timestop').disabled=!active;
 $('#timerstatus').textContent=active?(active.status==='paused'?'На паузе':'Идёт учёт времени'):'Таймер не запущен';drawClock();
 const list=$('#timelist');list.replaceChildren();if(!sessions.length)list.append(make('p','Записей пока нет.','empty'));
 for(const s of sessions.slice(0,50)){const row=make('div',undefined,'time-row'),d=make('div');d.append(make('b',categories[s.category]||s.category),make('small',`${formatLocal(s.started_at)} · ${s.status==='finished'?secs(s.duration_seconds):'Активная сессия'} · ${s.source==='manual'?'Вручную':'Таймер'}`));row.append(d);if(s.status==='finished')row.append(btn('Удалить',async()=>{if(confirm('Удалить запись времени?'))await api('/api/v1/time/'+s.id,'DELETE')}));list.append(row)}
 const summary=$('#timesummary');summary.replaceChildren();for(const [key,value] of Object.entries(report.categories)){const row=make('div',undefined,'status');row.append(make('span',categories[key]),make('b',secs(value)));summary.append(row)}
 summary.append(make('p','Наблюдение за приложениями: '+secs(report.activity_seconds)+' (отдельно)','muted'));
 for(const [name,value] of Object.entries(report.apps)){const row=make('div',undefined,'status');row.append(make('span',name),make('b',secs(value)));summary.append(row)}
}
function drawClock(){const s=activeTimerCache;if(!s){$('#timerclock').textContent='00:00:00';return}const end=s.status==='paused'?new Date(s.paused_at):new Date(Date.now()+serverClockOffsetMs);let t=Math.max(0,Math.floor((end-new Date(s.started_at))/1000)-s.paused_seconds);const pad=n=>String(n).padStart(2,'0');$('#timerclock').textContent=[Math.floor(t/3600),Math.floor(t%3600/60),t%60].map(pad).join(':')}
setInterval(()=>{if(page==='time')drawClock()},1000);
async function timerAction(action,body){try{await api('/api/v1/time/'+action,'POST',body);await refresh()}catch(e){showError(e)}}
$('#timestart').onclick=()=>timerAction('start',{task_id:$('#timertask').value||null,category:$('#timercategory').value});
$('#timepause').onclick=()=>timerAction('pause');$('#timeresume').onclick=()=>timerAction('resume');$('#timestop').onclick=()=>timerAction('stop');
async function openManual(){await listTaskOptions($('#manualform').elements.task_id);const f=$('#manualform');f.reset();$('#manualerror').hidden=true;const now=new Date();f.elements.end_at.value=localInput(now.toISOString());f.elements.start_at.value=localInput(new Date(now.getTime()-30*60000).toISOString());$('#manual-editor').showModal()}
$('#manualform').onsubmit=e=>{const f=e.currentTarget.elements;return saveForm(e,'/api/v1/time/manual',null,{category:f.category.value,task_id:f.task_id.value||null,start_at:toUTC(f.start_at.value),end_at:toUTC(f.end_at.value)},'#manual-editor','#manualerror')};

$('#clearactivity').onclick=async()=>{if(!confirm('Удалить ВСЮ автоматически собранную историю приложений? Записи таймера сохранятся.'))return;try{const result=await api('/api/v1/time/activity/history','DELETE');notice('Удалено записей: '+result.deleted);await refresh()}catch(err){showError(err)}};

// Education & Knowledge v0.3. Every user-controlled string is rendered as textContent.
let trackCache=[],selectedTrack='',editTrack=null,kbFolders=[],kbPages=[],kbFolderFilter='',editKB=null;
async function loadEducation(){
  trackCache=await api('/api/v1/education/tracks');
  const list=$('#tracklist');list.replaceChildren();
  for(const t of trackCache){
    const row=make('div',undefined,'study-row'),desc=make('div');
    desc.append(make('b',t.title),make('small',t.description||t.kind));row.append(desc);
    row.append(btn('Открыть',async()=>{selectedTrack=t.id;$('#trackselect').value=t.id;await loadStudyResults()},false));
    row.append(btn('Правка',()=>openTrack(t),false));
    row.append(btn('Удалить',async()=>{if(confirm(`Удалить «${t.title}» и все его результаты?`))await api('/api/v1/education/tracks/'+t.id,'DELETE')}));list.append(row);
  }
  if(!trackCache.length)list.append(make('p','Добавь шаблон или собственный предмет.','empty'));
  const sel=$('#trackselect');sel.replaceChildren(new Option('Выбери направление',''));
  for(const t of trackCache)sel.append(new Option(t.title,t.id));
  if(!trackCache.some(t=>t.id===selectedTrack))selectedTrack=trackCache[0]?.id||'';
  sel.value=selectedTrack;await loadStudyResults();
}
async function loadStudyResults(){
 const list=$('#studyresults'),stats=$('#studystats');list.replaceChildren();stats.replaceChildren();
 $('#addresult').disabled=!selectedTrack;
 if(!selectedTrack){list.append(make('p','Сначала добавь направление.','empty'));return}
 const [all,analytics]=await Promise.all([api('/api/v1/education/results?track_id='+encodeURIComponent(selectedTrack)),api('/api/v1/education/analytics/'+encodeURIComponent(selectedTrack))]);
 stats.append(make('p',`Записей: ${analytics.count} · Цель: ${analytics.track.target_score??'не указана'}`,'muted'));
 for(const [section,values] of Object.entries(analytics.sections)){
   const last=values.at(-1),box=make('div');box.append(make('b',section),make('small',`Последний результат: ${last.score}${last.max_score!==null?' / '+last.max_score:''} · ${last.date}`));
   if(last.max_score!==null){const bar=make('div',undefined,'study-bar'),fill=make('span');fill.style.width=Math.max(0,Math.min(100,100*last.score/last.max_score))+'%';bar.append(fill);box.append(bar)}
   stats.append(box);
 }
 for(const r of all){const row=make('div',undefined,'study-row'),desc=make('div');desc.append(make('b',`${r.section}: ${r.score}${r.max_score!==null?' / '+r.max_score:''}`),make('small',`${r.taken_on}${r.notes?' · '+r.notes:''}`));row.append(desc,btn('Удалить',async()=>{if(confirm('Удалить результат?'))await api('/api/v1/education/results/'+r.id,'DELETE')}));list.append(row)}
 if(!all.length)list.append(make('p','Пробников ещё нет.','empty'));
 await loadInsights();
}
function openTrack(t=null){editTrack=t;const f=$('#trackform');f.reset();$('#trackerror').hidden=true;$('#trackformtitle').textContent=t?'Изменить направление':'Новый предмет';for(const k of ['title','description','kind','target_score'])f.elements[k].value=t?(t[k]??''):({title:'',description:'',kind:'custom',target_score:''}[k]);$('#track-editor').showModal()}
$('#trackform').onsubmit=e=>{const f=e.currentTarget.elements;return saveForm(e,'/api/v1/education/tracks',editTrack?.id,{title:f.title.value,kind:f.kind.value,description:f.description.value,target_score:f.target_score.value===''?null:Number(f.target_score.value)},'#track-editor','#trackerror')};
for(const b of document.querySelectorAll('[data-preset]'))b.onclick=async()=>{try{const created=await api('/api/v1/education/tracks/preset/'+b.dataset.preset,'POST');selectedTrack=created.id;await refresh();notice('Шаблон добавлен.')}catch(e){showError(e)}};
$('#trackselect').onchange=e=>{selectedTrack=e.target.value;loadStudyResults().catch(showError)};
$('#addresult').onclick=()=>{if(!selectedTrack)return;const f=$('#resultform');f.reset();f.elements.taken_on.value=todayStr();$('#resulterror').hidden=true;$('#result-editor').showModal()};
$('#resultform').onsubmit=e=>{const f=e.currentTarget.elements;return saveForm(e,'/api/v1/education/results',null,{track_id:selectedTrack,section:f.section.value,score:Number(f.score.value),max_score:f.max_score.value===''?null:Number(f.max_score.value),taken_on:f.taken_on.value,notes:f.notes.value},'#result-editor','#resulterror')};

async function loadKnowledge(){
 [kbFolders,kbPages]=await Promise.all([api('/api/v1/knowledge/folders'),api('/api/v1/knowledge/pages?'+new URLSearchParams({q:$('#kbsearch').value,tag:$('#kbtag').value,folder_id:kbFolderFilter}))]);
 const folders=$('#folderlist');folders.replaceChildren();
 for(const f of kbFolders){const row=make('div',undefined,'folder-row'),desc=make('div');desc.append(make('b',f.title),make('small',f.parent_id?'Вложенная папка':'Корневая папка'));row.append(desc,btn('Открыть',async()=>{kbFolderFilter=f.id;await refresh()},false));row.append(btn('Удалить',async()=>{if(confirm('Удалить пустую папку?'))await api('/api/v1/knowledge/folders/'+f.id,'DELETE')}));folders.append(row)}
 if(!kbFolders.length)folders.append(make('p','Папок пока нет.','empty'));
 const list=$('#kblist');list.replaceChildren();
 if(kbFolderFilter)list.append(make('p',`Фильтр: ${kbFolders.find(f=>f.id===kbFolderFilter)?.title||'папка'}`,'muted'));
 for(const item of kbPages){const row=make('div',undefined,'kb-row'),d=make('div');d.append(make('b',item.title),make('small',(item.tags.length?'#'+item.tags.join(' #'):'Без тегов')+' · '+item.body.slice(0,80)));row.append(d,btn('Открыть',()=>viewKB(item),false),btn('Правка',()=>openKB(item),false),btn('Удалить',async()=>{if(confirm('Удалить страницу?'))await api('/api/v1/knowledge/pages/'+item.id,'DELETE')}));list.append(row)}
 if(!kbPages.length)list.append(make('p','Страниц не найдено.','empty'));
 const graph=await api('/api/v1/knowledge/graph');renderKnowledgeGraph(graph,$('#kbgraph'));

}
function setupFolderOptions(select,selected=''){select.replaceChildren(new Option('Без папки',''));for(const f of kbFolders)select.append(new Option(f.title,f.id));select.value=selected||''}
async function openKB(item=null){editKB=item;if(!kbFolders.length)kbFolders=await api('/api/v1/knowledge/folders');const f=$('#kbform');f.reset();$('#kberror').hidden=true;$('#kbformtitle').textContent=item?'Изменить страницу':'Новая страница';setupFolderOptions(f.elements.folder_id,item?.folder_id);f.elements.title.value=item?.title||'';f.elements.body.value=item?.body||'';f.elements.tags.value=item?.tags?.join(', ')||'';$('#kbeditpreview').hidden=true;$('#kbpreviewtoggle').textContent='Показать предпросмотр';$('#kb-editor').showModal()}
$('#kbform').onsubmit=e=>{const f=e.currentTarget.elements;const tags=f.tags.value.split(',').map(s=>s.trim()).filter(Boolean);return saveForm(e,'/api/v1/knowledge/pages',editKB?.id,{title:f.title.value,body:f.body.value,tags,folder_id:f.folder_id.value||null},'#kb-editor','#kberror')};
async function viewKB(item){$('#kbviewtitle').textContent=item.title;$('#kbviewmeta').textContent=item.tags.join(', ')||'Без тегов';renderMarkdown($('#kbviewbody'),item.body||'*Пустая страница*');const list=$('#kbbacklinks');list.replaceChildren();const incoming=await api('/api/v1/knowledge/pages/'+item.id+'/backlinks');for(const r of incoming)list.append(make('p','← '+r.title));if(!incoming.length)list.append(make('p','Обратных ссылок нет.','muted'));$('#kbviewedit').onclick=()=>{$('#kb-view').close();openKB(item)};$('#kb-view').showModal()}
$('#newfolder').onclick=async()=>{kbFolders=await api('/api/v1/knowledge/folders');const f=$('#folderform');f.reset();setupFolderOptions(f.elements.parent_id);f.elements.parent_id.options[0].textContent='Корневая папка';$('#foldererror').hidden=true;$('#folder-editor').showModal()};
$('#folderform').onsubmit=e=>{const f=e.currentTarget.elements;return saveForm(e,'/api/v1/knowledge/folders',null,{title:f.title.value,parent_id:f.parent_id.value||null},'#folder-editor','#foldererror')};
$('#allpages').onclick=()=>{kbFolderFilter='';refresh()};let kbDelay=null;for(const el of [$('#kbsearch'),$('#kbtag')])el.oninput=()=>{clearTimeout(kbDelay);kbDelay=setTimeout(refresh,250)};

// v0.3 alpha 2: comparable history. Graphs are created using SVG DOM, not raw HTML.
let insightsCache=null, selectedInsightGroup=0;
function num(x){return Number(x).toLocaleString('ru-RU',{maximumFractionDigits:2})}
function drawInsights(){
  const panel=$('#insightsummary'),chart=$('#insightchart');panel.replaceChildren();chart.replaceChildren();
  if(!insightsCache||!insightsCache.groups.length){panel.append(make('p','За выбранный период нет результатов.','empty'));return}
  const selector=$('#insightgroup'),groups=insightsCache.groups;selectedInsightGroup=Math.max(0,Math.min(selectedInsightGroup,groups.length-1));selector.value=String(selectedInsightGroup);
  const group=groups[selectedInsightGroup],scale=group.max_score!==null?' / '+num(group.max_score):'';
  const metrics=make('div',undefined,'insight-metric');
  for(const [k,v] of [['Записей',group.count],['Средний',num(group.average)+scale],['Лучший',num(group.best)+scale],['Последний',num(group.latest)+scale],['К предыдущему',group.change_from_previous===null?'—':(group.change_from_previous>0?'+':'')+num(group.change_from_previous)]]){
    const box=make('div');box.append(make('small',k),make('b',String(v)));metrics.append(box)
  }
  panel.append(make('p',`${group.section}${group.max_score!==null?' · шкала '+num(group.max_score):' · максимум не указан'}`),metrics);
  const pts=group.points;if(!pts.length)return;
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 560 215');svg.setAttribute('role','img');svg.setAttribute('aria-label',`Результаты ${group.section} по датам`);
  const mk=(tag,attrs)=>{const el=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,String(v));return el};
  const maxY=Math.max(group.max_score||0,...pts.map(p=>p.score),1),minY=0;
  const left=42,right=545,top=20,bottom=170,wx=right-left,hy=bottom-top;
  for(let i=0;i<=4;i++){
    const y=bottom-hy*i/4,v=minY+(maxY-minY)*i/4;
    svg.append(mk('line',{x1:left,y1:y,x2:right,y2:y,stroke:'var(--border)','stroke-width':'1'}));
    const t=mk('text',{x:left-6,y:y+4,'font-size':11,fill:'var(--muted)','text-anchor':'end'});t.textContent=num(v);svg.append(t)
  }
  const xy=pts.map((p,i)=>[pts.length===1?(left+right)/2:left+(wx*i)/(pts.length-1),bottom-hy*(p.score-minY)/(maxY-minY)]);
  if(pts.length>1)svg.append(mk('polyline',{points:xy.map(p=>p.join(',')).join(' '),fill:'none',stroke:'var(--accent)','stroke-width':2.5,'stroke-linejoin':'round'}));
  for(let i=0;i<xy.length;i++){
    const [x,y]=xy[i];const dot=mk('circle',{cx:x,cy:y,r:4,fill:'var(--accent)'}),tt=document.createElementNS(ns,'title');tt.textContent=`${pts[i].date}: ${num(pts[i].score)}${scale}`;dot.append(tt);svg.append(dot)
  }
  for(const [x,v] of [[left,pts[0].date],[right,pts.at(-1).date]]){
    const t=mk('text',{x,y:192,'font-size':11,fill:'var(--muted)','text-anchor':x===left?'start':'end'});t.textContent=v;svg.append(t)
  }
  chart.append(svg);
  panel.append(make('p',`От первого к последнему: ${group.change_from_first===null?'недостаточно данных':(group.change_from_first>0?'+':'')+num(group.change_from_first)+' балла(ов)'}`,'muted'));
}
async function loadInsights(){
  const out=$('#insightsummary'),sel=$('#insightgroup');out.replaceChildren();$('#insightchart').replaceChildren();
  if(!selectedTrack){sel.replaceChildren(new Option('Выбери направление',''));return}
  insightsCache=await api('/api/v1/education/insights/'+encodeURIComponent(selectedTrack)+'?days='+$('#insightperiod').value);
  const last=sel.value;sel.replaceChildren();for(let i=0;i<insightsCache.groups.length;i++){
    const g=insightsCache.groups[i];sel.append(new Option(g.section+(g.max_score!==null?' / '+num(g.max_score):' (без максимума)'),String(i)));
  }
  selectedInsightGroup=Number(last)||0;drawInsights();
}
$('#insightperiod').onchange=()=>loadInsights().catch(showError);
$('#insightgroup').onchange=()=>{selectedInsightGroup=Number($('#insightgroup').value)||0;drawInsights()};

// v0.3 alpha 2: flashcards. Ratings are explicit, no unapproved background scheduling.
let selectedDeck='',flashDecks=[],deckEdit=null,cardEdit=null,highlightCardFromSearch=null,flashImportContent=null,flashImportDeck=null,flashShowCount=100;
async function loadFlashcards(){
  const [decks,summary]=await Promise.all([api('/api/v1/flashcards/decks'),api('/api/v1/flashcards/summary')]);flashDecks=decks;
  $('#decksummary').replaceChildren(...[['Колоды',summary.decks],['Карточки',summary.cards],['К повторению',summary.due],['Ответов сегодня',summary.reviewed_today]].map(([name,value])=>make('span',name+': '+value)));
  const rows=$('#decklist'),select=$('#deckselect');rows.replaceChildren();select.replaceChildren(new Option('Выбери колоду',''));
  if(!decks.some(d=>d.id===selectedDeck))selectedDeck=decks[0]?.id||'';
  for(const d of decks){
    const row=make('div',undefined,'deck-row');row.classList.toggle('selected',selectedDeck===d.id);
    const box=make('div');box.append(make('b',d.title),make('small',`${d.due} к повторению · ${d.total} всего${d.description?' · '+d.description:''}`));row.append(box);
    row.append(btn('Открыть',async()=>{selectedDeck=d.id;flashShowCount=100;invalidateFlashImport();await loadFlashcards()},false),btn('Правка',()=>openDeck(d),false),btn('Удалить',async()=>{if(confirm('Удалить всю колоду вместе с карточками и историей повторений?')){await api('/api/v1/flashcards/decks/'+d.id,'DELETE');selectedDeck=''} }));rows.append(row);
    select.append(new Option(d.title,d.id));
  }
  if(!decks.length)rows.append(make('p','Создай первую колоду.','empty'));
  select.value=selectedDeck;$('#addcard').disabled=!selectedDeck;
  await loadDeckCards();
  await loadFlashForecast();
}

async function loadDeckCards(){
  const list=$('#cardlist'),zone=$('#reviewzone');list.replaceChildren();zone.replaceChildren();
  if(!selectedDeck){zone.append(make('p','Сначала создай или выбери колоду.','empty'));return}
  const all=await api('/api/v1/flashcards/decks/'+encodeURIComponent(selectedDeck)+'/cards?limit=2000');
  const due=all.filter(c=>c.due_on<=todayStr());
  if(!due.length){zone.append(make('h2','На сегодня всё!'),make('p',`В колоде ${all.length} карточек. Следующее повторение появится по расписанию.`,'muted'))}
  else showReview(due[0],due.length);
  if(highlightCardFromSearch){const index=all.findIndex(card=>card.id===highlightCardFromSearch);if(index>=flashShowCount)flashShowCount=index+1}
  for(const c of all.slice(0,flashShowCount)){
    const row=make('div',undefined,'card-row'),box=make('div');box.append(make('b',c.front),make('small',`Ответ: ${c.back.slice(0,120)} · Следующее: ${c.due_on} · Интервал: ${c.interval_days} дн.`));row.append(box);
    row.append(btn('Правка',()=>openCard(c),false),btn('Удалить',async()=>{if(confirm('Удалить карточку и историю повторений?'))await api('/api/v1/flashcards/cards/'+c.id,'DELETE')}));
    if(highlightCardFromSearch===c.id){row.classList.add('flash-highlight');setTimeout(()=>row.scrollIntoView({block:'center',behavior:'instant'}),0);highlightCardFromSearch=null}
    list.append(row);
  }
  if(all.length>flashShowCount){
    list.append(btn(`Показать ещё (${Math.min(100,all.length-flashShowCount)} из ${all.length-flashShowCount})`,()=>{flashShowCount+=100;return loadDeckCards()},false));
  }
  if(!all.length)list.append(make('p','Пока нет карточек.','empty'));
}
function showReview(card,count){
  const zone=$('#reviewzone');zone.replaceChildren(make('small',`Сегодня осталось: ${count}`),make('div',card.front,'review-question'));
  const reveal=btn('Показать ответ',()=>{
    reveal.remove();const answer=make('div',card.back,'review-answer');zone.append(answer);
    if(card.note)zone.append(make('p',card.note,'muted'));
    const bar=make('div',undefined,'review-actions');
    for(const [rating,label] of [['again','Снова'],['hard','Трудно'],['good','Хорошо'],['easy','Легко']]){
      bar.append(btn(label,async()=>{await api('/api/v1/flashcards/cards/'+card.id+'/review','POST',{rating});await loadFlashcards()},false));
    }
    zone.append(bar)
  },false);reveal.classList.add('primary');zone.append(reveal);
}
async function openDeck(deck=null){deckEdit=deck;const f=$('#deckform');f.reset();$('#deckerror').hidden=true;$('#deckformtitle').textContent=deck?'Правка колоды':'Новая колода';
 const tracks=await api('/api/v1/education/tracks'),select=f.elements.track_id;select.replaceChildren(new Option('Без направления',''));
 for(const t of tracks)select.append(new Option(t.title,t.id));f.elements.title.value=deck?.title||'';f.elements.description.value=deck?.description||'';select.value=deck?.track_id||'';$('#deck-editor').showModal();}
function openCard(card=null){cardEdit=card;if(!selectedDeck)return;const f=$('#cardform');f.reset();$('#carderror').hidden=true;$('#cardformtitle').textContent=card?'Правка карточки':'Новая карточка';for(const k of ['front','back','note'])f.elements[k].value=card?.[k]||'';$('#card-editor').showModal()}
$('#deckselect').onchange=()=>{selectedDeck=$('#deckselect').value;flashShowCount=100;invalidateFlashImport();loadFlashcards().catch(showError)};
$('#adddeck').onclick=()=>openDeck().catch(showError);
$('#addcard').onclick=()=>openCard();
$('#deckform').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements,button=e.currentTarget.querySelector('.primary');button.disabled=true;
 try{const saved=await api('/api/v1/flashcards/decks'+(deckEdit?'/'+deckEdit.id:''),deckEdit?'PATCH':'POST',{title:f.title.value,description:f.description.value,track_id:f.track_id.value||null});selectedDeck=saved.id;$('#deck-editor').close();await refresh()}catch(err){showError(err,'#deckerror')}finally{button.disabled=false}};
$('#cardform').onsubmit=async e=>{e.preventDefault();if(!selectedDeck)return;const f=e.currentTarget.elements,button=e.currentTarget.querySelector('.primary');button.disabled=true;
 try{await api(cardEdit?'/api/v1/flashcards/cards/'+cardEdit.id:'/api/v1/flashcards/decks/'+selectedDeck+'/cards',cardEdit?'PATCH':'POST',{front:f.front.value,back:f.back.value,note:f.note.value});$('#card-editor').close();await refresh()}catch(err){showError(err,'#carderror')}finally{button.disabled=false}};

// Personal OS 3.0 RC2: safe, confirmed local CSV/TSV flashcard portability.
function invalidateFlashImport(message='Выбери колоду и файл.'){
 flashImportContent=null;flashImportDeck=null;
 $('#flash-import-apply').disabled=true;
 $('#flash-import-state').textContent=message;
 $('#flash-import-examples').replaceChildren();
}
async function loadFlashForecast(){
 const place=$('#flash-forecast');place.replaceChildren();
 const forecast=await api('/api/v1/flashcards/forecast?days=14');
 const biggest=Math.max(1,...forecast.days.map(item=>item.due));
 for(const item of forecast.days){
  const row=make('div',undefined,'forecast-row');
  row.append(make('small',item.day.slice(5)));
  const outer=make('div',undefined,'forecast-track'),bar=make('div',undefined,'forecast-bar');
  bar.style.width=(100*item.due/biggest)+'%';outer.append(bar);row.append(outer,make('small',String(item.due)));place.append(row);
 }
}
$('#flash-import-file').onchange=()=>invalidateFlashImport('Файл выбран. Нажми «Проверить импорт».');
$('#flash-import-preview').onclick=async()=>{
 const file=$('#flash-import-file').files[0];
 if(!selectedDeck){notice('Сначала выбери колоду.');return}
 if(!file){notice('Выбери CSV или TSV файл.');return}
 if(file.size>512*1024){invalidateFlashImport('Файл слишком большой: максимум 512 КБ.');return}
 const button=$('#flash-import-preview');button.disabled=true;invalidateFlashImport('Проверка файла…');
 try{
  const contents=await file.text();
  const deckAtStart=selectedDeck;
  const result=await api('/api/v1/flashcards/decks/'+encodeURIComponent(deckAtStart)+'/import/preview','POST',{content:contents});
  if(deckAtStart!==selectedDeck){invalidateFlashImport('Колода изменилась: повтори проверку.');return}
  flashImportContent=contents;flashImportDeck=deckAtStart;
  $('#flash-import-apply').disabled=result.importable===0;
  $('#flash-import-state').textContent=`Всего: ${result.total}. Новых: ${result.importable}. Дубликатов: ${result.duplicates}.`;
  const examples=$('#flash-import-examples');examples.replaceChildren();
  for(const c of result.examples)examples.append(make('p',c.front+' → '+c.back.slice(0,100),'muted'));
 }catch(e){invalidateFlashImport('Ошибка проверки: '+e.message)}finally{button.disabled=false}
};
$('#flash-import-apply').onclick=async()=>{
 if(!flashImportContent||flashImportDeck!==selectedDeck){invalidateFlashImport('Сначала повтори проверку.');return}
 if(!confirm('Добавить новые карточки в выбранную колоду? Существующие повторения не изменятся.'))return;
 const button=$('#flash-import-apply');button.disabled=true;
 try{
  const r=await api('/api/v1/flashcards/decks/'+encodeURIComponent(selectedDeck)+'/import','POST',{content:flashImportContent});
  invalidateFlashImport(`Импортировано: ${r.imported}; дубликатов пропущено: ${r.duplicates}.`);
  await loadFlashcards();
 }catch(e){invalidateFlashImport('Ошибка импорта: '+e.message)}
};
$('#flash-export').onclick=async()=>{
 if(!selectedDeck){notice('Сначала выбери колоду.');return}
 try{
  const response=await fetch('/api/v1/flashcards/decks/'+encodeURIComponent(selectedDeck)+'/export.csv');
  if(!response.ok)throw Error('Не удалось экспортировать карточки');
  const url=URL.createObjectURL(await response.blob());const link=make('a');link.href=url;link.download='personal-os-flashcards.csv';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
 }catch(e){showError(e)}
};

// Safe local Markdown reader: uses DOM nodes only, never raw HTML/innerHTML.
function renderInline(parent,text){
  const re=/(\[\[([^\]\n]+)\]\]|!\[([^\]]*)\]\(([^)]+)\)|\[([^\]]+)\]\(([^)]+)\)|\*\*([^*]+)\*\*|~~([^~]+)~~|\*([^*]+)\*|`([^`]+)`)/g;
  let pos=0,m;
  const external=(url,label)=>{try{const parsed=new URL(url);if(!['http:','https:'].includes(parsed.protocol))throw Error();const a=make('a',label);a.href=parsed.href;a.target='_blank';a.rel='noopener noreferrer';return a}catch{return make('span',label+' (ссылка недоступна)')}};
  while((m=re.exec(text))!==null){if(m.index>pos)parent.append(document.createTextNode(text.slice(pos,m.index)));
    let el;if(m[2]){const name=m[2];el=make('button','[['+name+']]','muted-link');el.type='button';el.onclick=async()=>{try{const found=await api('/api/v1/knowledge/pages?'+new URLSearchParams({q:name}));const match=found.find(p=>p.title.trim().toLowerCase()===name.trim().toLowerCase());if(!match){notice('Страница «'+name+'» не найдена');return}$('#kb-view').close();await viewKB(match)}catch(err){showError(err)}}}
    else if(m[3]!==undefined)el=external(m[4],m[3]?'Изображение: '+m[3]:'Ссылка на изображение');
    else if(m[5]!==undefined)el=external(m[6],m[5]);
    else if(m[7]!==undefined)el=make('strong',m[7]);
    else if(m[8]!==undefined)el=make('del',m[8]);
    else if(m[9]!==undefined)el=make('em',m[9]);
    else el=make('code',m[10]);
    parent.append(el);pos=re.lastIndex;
  }
  if(pos<text.length)parent.append(document.createTextNode(text.slice(pos)));
}
function renderMarkdown(container,source){
  container.replaceChildren();const lines=String(source).replace(/\r\n?/g,'\n').split('\n');let i=0;
  const isTableSep=s=>{const cells=s.trim().replace(/^\||\|$/g,'').split('|').map(x=>x.trim());return cells.length>=2&&cells.every(x=>/^:?-{3,}:?$/.test(x))};
  const cells=s=>s.trim().replace(/^\||\|$/g,'').split('|').map(x=>x.trim());
  while(i<lines.length){const raw=lines[i],line=raw.trim();if(!line){i++;continue}
    const fence=/^```([\w+-]*)\s*$/.exec(line);if(fence){i++;const code=[];while(i<lines.length&&!/^```\s*$/.test(lines[i].trim()))code.push(lines[i++]);if(i<lines.length)i++;const pre=make('pre'),node=make('code',code.join('\n'));if(fence[1])node.dataset.language=fence[1];pre.append(node);container.append(pre);continue}
    if(/^(-{3,}|\*{3,}|_{3,})$/.test(line)){container.append(make('hr'));i++;continue}
    const heading=/^(#{1,6})\s+(.+)$/.exec(line);if(heading){const h=make('h'+heading[1].length);renderInline(h,heading[2]);container.append(h);i++;continue}
    if(line.startsWith('>')){const q=make('blockquote');while(i<lines.length&&lines[i].trim().startsWith('>')){const p=make('p');renderInline(p,lines[i].trim().replace(/^>\s?/,''));q.append(p);i++}container.append(q);continue}
    if(i+1<lines.length&&line.includes('|')&&isTableSep(lines[i+1])){const table=make('table'),thead=make('thead'),tr=make('tr');for(const v of cells(line)){const th=make('th');renderInline(th,v);tr.append(th)}thead.append(tr);table.append(thead);i+=2;const tbody=make('tbody');while(i<lines.length&&lines[i].trim()&&lines[i].includes('|')){const row=make('tr');for(const v of cells(lines[i])){const td=make('td');renderInline(td,v);row.append(td)}tbody.append(row);i++}table.append(tbody);container.append(table);continue}
    const item=/^([-*+]\s+|\d+\.\s+)(.*)$/.exec(line);if(item){const ordered=/^\d/.test(item[1]),list=make(ordered?'ol':'ul');while(i<lines.length){const match=/^([-*+]\s+|\d+\.\s+)(.*)$/.exec(lines[i].trim());if(!match||/^\d/.test(match[1])!==ordered)break;const li=make('li'),check=/^\[([xX ])\]\s*(.*)$/.exec(match[2]);if(check){const box=make('input');box.type='checkbox';box.disabled=true;box.checked=check[1].toLowerCase()==='x';li.append(box);renderInline(li,' '+check[2])}else renderInline(li,match[2]);list.append(li);i++}container.append(list);continue}
    const p=make('p');const group=[];while(i<lines.length&&lines[i].trim()&&!/^\s*(#{1,6}\s|>|```|[-*+]\s|\d+\.\s)/.test(lines[i]))group.push(lines[i++].trim());if(!group.length){group.push(lines[i++])}renderInline(p,group.join('\n'));container.append(p);
  }
}
$('#kbpreviewtoggle').onclick=()=>{const preview=$('#kbeditpreview');preview.hidden=!preview.hidden;$('#kbpreviewtoggle').textContent=preview.hidden?'Показать предпросмотр':'Скрыть предпросмотр';if(!preview.hidden)renderMarkdown(preview,$('#kbform').elements.body.value)};
$('#kbform').elements.body.addEventListener('input',()=>{if(!$('#kbeditpreview').hidden)renderMarkdown($('#kbeditpreview'),$('#kbform').elements.body.value)});
// Unified modules — DOM-only rendering; all user text goes through textContent.
let selectedProject='',projectRows=[],editingWorkItem=null;
function openWorkEditor(item){
  editingWorkItem=item;
  const f=$('#workeditform');f.reset();$('#workediterror').hidden=true;
  f.elements.title.value=item.title;f.elements.stage.value=item.stage;f.elements.due_on.value=item.due_on||'';
  $('#work-editor').showModal();f.elements.title.focus();
}
$('#workeditform').onsubmit=async e=>{
  e.preventDefault();if(!editingWorkItem)return;
  const f=e.currentTarget.elements,submit=e.currentTarget.querySelector('[type=submit]');submit.disabled=true;
  try{
    await api('/api/v1/projects/items/'+editingWorkItem.id,'PATCH',{title:f.title.value,stage:f.stage.value,due_on:f.due_on.value||null});
    $('#work-editor').close();editingWorkItem=null;await refresh();notice('Задача проекта обновлена.');
  }catch(err){showError(err,'#workediterror')}finally{submit.disabled=false}
};
async function loadProjects(){
 const rows=await api('/api/v1/projects');projectRows=rows;
 const list=$('#projectlist'),sel=$('#projectselect');list.replaceChildren();sel.replaceChildren(new Option('Выбери проект',''));
 if(!rows.some(p=>p.id===selectedProject))selectedProject=rows[0]?.id||'';
 for(const p of rows){const r=make('div',undefined,'unified-row'),d=make('div');d.append(make('b',p.title),make('small',`${p.status} · ${p.done}/${p.items} выполнено${p.deadline?' · '+p.deadline:''}`));r.append(d,btn('Открыть',async()=>{selectedProject=p.id;await loadProjects()},false),btn('Удалить',async()=>{if(confirm('Удалить проект, доску и этапы?')){await api('/api/v1/projects/'+p.id,'DELETE');if(selectedProject===p.id)selectedProject=''}}));list.append(r);sel.append(new Option(p.title,p.id))}
 if(!rows.length)list.append(make('p','Пока нет проектов.','empty'));sel.value=selectedProject;
 await loadProjectBoard();
}
async function loadProjectBoard(){
 const board=$('#projectboard'),milestoneList=$('#milestonelist');board.replaceChildren();milestoneList.replaceChildren();
 $('#workform').querySelector('button').disabled=!selectedProject;$('#milestoneform').querySelector('button').disabled=!selectedProject;
 if(!selectedProject){board.append(make('p','Выбери проект.','empty'));return}
 const [items,milestones]=await Promise.all([api('/api/v1/projects/'+selectedProject+'/items'),api('/api/v1/projects/'+selectedProject+'/milestones')]);
 for(const [stage,label] of [['backlog','Backlog'],['todo','В плане'],['doing','В работе'],['done','Готово']]){
   const col=make('div',undefined,'kanban-col');col.append(make('h3',label+' · '+items.filter(i=>i.stage===stage).length));
   col.ondragover=e=>{if(!e.dataTransfer.types.includes('application/x-personal-os-item'))return;e.preventDefault();col.classList.add('drag-over')};
   col.ondragleave=e=>{if(!col.contains(e.relatedTarget))col.classList.remove('drag-over')};
   col.ondrop=async e=>{e.preventDefault();col.classList.remove('drag-over');const id=e.dataTransfer.getData('application/x-personal-os-item');
     if(!items.some(x=>x.id===id))return;
     try{await api('/api/v1/projects/items/'+id,'PATCH',{stage});await loadProjectBoard()}catch(err){showError(err);await loadProjectBoard()}
   };
   for(const item of items.filter(i=>i.stage===stage)){
     const card=make('div',undefined,'mini-card');card.draggable=true;
     card.ondragstart=e=>{e.dataTransfer.setData('application/x-personal-os-item',item.id);e.dataTransfer.effectAllowed='move';card.classList.add('dragging')};
     card.ondragend=()=>card.classList.remove('dragging');
     card.append(make('b',item.title));
     if(item.due_on)card.append(make('small','Срок: '+item.due_on));
     const controls=make('div',undefined,'toolbar wrap'),change=make('select');for(const [value,name] of [['backlog','Backlog'],['todo','В плане'],['doing','В работе'],['done','Готово']])change.append(new Option(name,value));change.value=item.stage;
     change.setAttribute('aria-label','Статус '+item.title);change.onchange=async()=>{try{await api('/api/v1/projects/items/'+item.id,'PATCH',{stage:change.value});await loadProjects()}catch(e){showError(e)}};
     controls.append(change,btn('Правка',()=>openWorkEditor(item),false),btn('Удалить',async()=>{if(confirm(`Удалить задачу проекта «${item.title}»?`))await api('/api/v1/projects/items/'+item.id,'DELETE')}));card.append(controls);col.append(card);
   }board.append(col);
 }
 for(const m of milestones){const r=make('div',undefined,'unified-row'),d=make('div');d.append(make('b',(m.completed?'✓ ':'○ ')+m.title),make('small',m.due_on||'Без срока'));r.append(d,btn(m.completed?'Вернуть':'Готово',()=>api('/api/v1/projects/milestones/'+m.id+'/toggle','POST')));milestoneList.append(r)}
}
$('#projectselect').onchange=()=>{selectedProject=$('#projectselect').value;loadProjectBoard().catch(showError)};
$('#projectform').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements;try{const p=await api('/api/v1/projects','POST',{title:f.title.value,description:f.description.value,mode:f.mode.value,deadline:f.deadline.value||null});selectedProject=p.id;e.target.reset();await refresh()}catch(err){showError(err)}};
$('#workform').onsubmit=async e=>{e.preventDefault();if(!selectedProject)return;const f=e.currentTarget.elements;try{await api('/api/v1/projects/'+selectedProject+'/items','POST',{title:f.title.value,stage:f.stage.value});e.target.reset();await refresh()}catch(err){showError(err)}};
$('#milestoneform').onsubmit=async e=>{e.preventDefault();if(!selectedProject)return;const f=e.currentTarget.elements;try{await api('/api/v1/projects/'+selectedProject+'/milestones','POST',{title:f.title.value,due_on:f.due_on.value||null});e.target.reset();await refresh()}catch(err){showError(err)}};

async function loadHabits(){const rows=await api('/api/v1/habits'),area=$('#habitlist');area.replaceChildren();if(!rows.length)area.append(make('p','Добавь первую привычку.','empty'));
 for(const h of rows){const row=make('div',undefined,'habit-row'),top=make('div',undefined,'unified-row'),header=make('div');header.append(make('b',h.title),make('small',`${h.completed_this_week}/7 дней · ${h.source==='manual'?'Ручная отметка':'Авто: '+h.min_minutes+' мин'}`));top.append(header,btn('Удалить',async()=>{if(confirm('Удалить привычку и историю отметок?'))await api('/api/v1/habits/'+h.id,'DELETE')}));row.append(top);
 const week=make('div',undefined,'habit-week');for(const day of h.week){const b=btn(day.day.slice(8)+(day.done?' ✓':''),async()=>{await api('/api/v1/habits/'+h.id+'/entry','POST',{day:day.day,completed:!day.done})});b.title=day.day;b.classList.toggle('marked',day.done);week.append(b)}row.append(week);area.append(row)} }
$('#habitform').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements;try{await api('/api/v1/habits','POST',{title:f.title.value,frequency:f.frequency.value,weekly_target:+f.weekly_target.value,source:f.source.value,min_minutes:+f.min_minutes.value});e.target.reset();await refresh()}catch(err){showError(err)}};

const cashFmt=(s,cur)=>`${s} ${cur}`;
async function loadFinance(){const [accounts,txs,budgets,savings,summary]=await Promise.all([api('/api/v1/finance/accounts'),api('/api/v1/finance/transactions'),api('/api/v1/finance/budgets'),api('/api/v1/finance/savings'),api('/api/v1/finance/summary')]);
 const a=$('#accountlist'),t=$('#transactionlist'),b=$('#budgetlist'),g=$('#savinglist'),bal=$('#balances'),sel=$('#transactionform').elements.account_id;
 for(const el of [a,t,b,g,bal])el.replaceChildren();sel.replaceChildren();for(const x of accounts){sel.append(new Option(x.title+' ('+x.currency+')',x.id));const row=make('div',undefined,'unified-row'),text=make('div');text.append(make('b',x.title),make('small',cashFmt(x.balance,x.currency)));row.append(text,btn('Удалить',async()=>{if(confirm('Удалить пустой счёт?'))await api('/api/v1/finance/accounts/'+x.id,'DELETE')}));a.append(row)}
 for(const [currency,value] of Object.entries(summary.balances_by_currency))bal.append(make('p',`Всего ${currency}: ${cashFmt(value,currency)}`));
 for(const x of txs.slice(0,60)){const row=make('div',undefined,'unified-row'),text=make('div');text.append(make('b',(x.type==='income'?'+':'−')+x.amount+' · '+x.category),make('small',x.occurred_on+(x.description?' · '+x.description:'')));row.append(text,btn('Удалить',async()=>{if(confirm('Удалить финансовую операцию?'))await api('/api/v1/finance/transactions/'+x.id,'DELETE')}));t.append(row)}
 for(const x of budgets){const row=make('div',undefined,'unified-row'),text=make('div');text.append(make('b',x.category+' · '+x.month),make('small',`${x.spent} / ${x.limit} ${x.currency} · остаток: ${x.remaining}`));row.append(text,btn('Удалить',()=>api('/api/v1/finance/budgets/'+x.id,'DELETE')));b.append(row)}
 for(const x of savings){const row=make('div',undefined,'unified-row'),text=make('div');text.append(make('b',x.title),make('small',`${x.saved} / ${x.target} ${x.currency} · ${x.progress}%`));const progress=make('progress');progress.max=100;progress.value=Math.min(100,x.progress);text.append(progress);row.append(text,btn('Удалить',()=>api('/api/v1/finance/savings/'+x.id,'DELETE')));g.append(row)}
 if(!accounts.length)a.append(make('p','Создай первый счёт.','empty'));
 if(!txs.length)t.append(make('p','Операций пока нет.','empty'));
 $('#transactionform').querySelector('button').disabled=!accounts.length;
}
function formSender(id,path,body){const form=$(id);form.onsubmit=async e=>{e.preventDefault();try{await api(path,'POST',body(form.elements));form.reset();if(id==='#transactionform')form.elements.occurred_on.value=todayStr();if(id==='#budgetform')form.elements.month.value=todayStr().slice(0,7);await refresh()}catch(err){showError(err)}}}
formSender('#accountform','/api/v1/finance/accounts',f=>({title:f.title.value,currency:f.currency.value,opening_balance:f.opening_balance.value}));
formSender('#transactionform','/api/v1/finance/transactions',f=>({account_id:f.account_id.value,type:f.type.value,amount:f.amount.value,category:f.category.value,description:f.description.value,occurred_on:f.occurred_on.value}));
formSender('#budgetform','/api/v1/finance/budgets',f=>({month:f.month.value,currency:f.currency.value,category:f.category.value,limit:f.limit.value}));
formSender('#savingform','/api/v1/finance/savings',f=>({title:f.title.value,currency:f.currency.value,saved:f.saved.value,target:f.target.value}));
$('#transactionform').elements.occurred_on.value=todayStr();$('#budgetform').elements.month.value=todayStr().slice(0,7);

async function loadAutomation(){const [rules,runs,notifications]=await Promise.all([api('/api/v1/automation/rules'),api('/api/v1/automation/runs'),api('/api/v1/automation/notifications')]);const list=$('#rulelist'),hist=$('#runlist'),noti=$('#notificationlist');list.replaceChildren();hist.replaceChildren();noti.replaceChildren();
 for(const r of rules){const row=make('div',undefined,'unified-row'),d=make('div');d.append(make('b',r.title),make('small',`${r.event} → ${r.action} · ${r.enabled?'Включено':'Выключено'}`));row.append(d,btn(r.enabled?'Выключить':'Включить',()=>api('/api/v1/automation/rules/'+r.id,'PATCH',{title:r.title,enabled:!r.enabled,event:r.event,filter_category:r.filter_category,action:r.action,action_text:r.action_text})),btn('Удалить',()=>api('/api/v1/automation/rules/'+r.id,'DELETE')));list.append(row)}
 for(const r of runs.slice(0,20)){hist.append(make('p',`${r.status==='ok'?'✓':'!'} ${r.event}: ${r.message}`,'muted'))}
 for(const n of notifications){const row=make('div',undefined,'unified-row'),d=make('div');d.append(make('span',(n.read?'':'● ')+n.text));row.append(d);if(!n.read)row.append(btn('Прочитано',()=>api('/api/v1/automation/notifications/'+n.id+'/read','POST')));noti.append(row)}
 if(!rules.length)list.append(make('p','Правил пока нет.','empty'));if(!runs.length)hist.append(make('p','Пока нет срабатываний.','muted'));
}
$('#automationform').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements;try{await api('/api/v1/automation/rules','POST',{title:f.title.value,enabled:f.enabled.checked,event:f.event.value,filter_category:f.filter_category.value,action:f.action.value,action_text:f.action_text.value});e.target.reset();await refresh()}catch(err){showError(err)}};

async function loadAssistant(){
 const [st,data]=await Promise.all([api('/api/v1/assistant/status'),api('/api/v1/assistant/insights')]);
 $('#assistantstatus').textContent=st.cloud_available?'Облачный ключ доступен в окружении; отправка только по подтверждению.':'Облачная модель не настроена, локальный режим доступен.';
 const panel=$('#insightlist');panel.replaceChildren();
 for(const item of data.insights){
  const row=make('div',undefined,'unified-row'),d=make('div');
  d.append(make('b',item.title),make('small',item.detail),make('small',item.action));row.append(d);
  const b=btn('Открыть',()=>{const target=document.querySelector(`nav button[data-page="${item.section}"]`);if(target)target.click()});
  row.append(b);panel.append(row);
 }
}
$('#refreshinsights').onclick=()=>loadAssistant().catch(showError);
$('#askform').onsubmit=async e=>{e.preventDefault();const f=e.currentTarget.elements,provider=f.provider.value;
 if(provider==='cloud'&&!confirm('Отправить вопрос и агрегированную статистику задач, проектов и экзаменов внешнему API?'))return;
 const button=e.currentTarget.querySelector('button');button.disabled=true;
 try{const result=await api('/api/v1/assistant/ask','POST',{question:f.question.value,provider});$('#assistantanswer').replaceChildren(make('p',result.answer),make('small',result.provider==='cloud'?'Отправлено в облако по запросу':'Локальные правила без облака'))}
 catch(err){showError(err)}finally{button.disabled=false}
};
async function loadReports(){
  const params=reportWeekStart?'?'+new URLSearchParams({week_start:reportWeekStart}):'';
  const data=await api('/api/v1/reports/weekly'+params);
  reportWeekStart=data.start;
  $('#reportperiod').textContent=`${data.start} — ${data.end} · ${data.timezone}`;
  $('#reportdownload').href='/api/v1/reports/weekly.md?'+new URLSearchParams({week_start:data.start});
  const metrics=$('#reportmetrics');metrics.replaceChildren();
  for(const [label,value,field] of [
    ['Завершено задач',String(data.totals.completed_tasks),'completed_tasks'],
    ['Всего учёта',Math.round(data.totals.tracked_seconds/60)+' мин','tracked_seconds'],
    ['Время учёбы',Math.round(data.totals.study_seconds/60)+' мин','study_seconds'],
    ['Отметки привычек',String(data.totals.habit_checkins),'habit_checkins'],
    ['Результаты пробников',String(data.totals.study_results),null],
    ['Активные цели',String(data.active_goals),null]]){
    const card=make('div',undefined,'report-metric');card.append(make('small',label),make('strong',value));
    if(field){const delta=data.compared_to_previous[field];const n=field.endsWith('seconds')?Math.round(delta/60)+' мин':String(delta);card.append(make('small',(delta>0?'+':'')+n+' к прошлой неделе','muted'))}
    metrics.append(card);
  }
  const chart=$('#reportchart');chart.replaceChildren();const maximum=Math.max(60,...data.days.map(d=>d.study_seconds));
  for(const d of data.days){const row=make('div',undefined,'report-day');row.append(make('span',d.weekday+' '+d.date.slice(8)));
    const track=make('div',undefined,'report-track'),fill=make('div',undefined,'report-fill');fill.style.width=(100*d.study_seconds/maximum)+'%';track.append(fill);
    row.append(track,make('span',Math.round(d.study_seconds/60)+' мин'));chart.append(row)}
  const results=$('#reportresults');results.replaceChildren();
  if(!data.latest_results.length)results.append(make('p','За неделю нет записанных пробников.','empty'));
  for(const result of data.latest_results){const row=make('div',undefined,'unified-row');const d=make('div');d.append(make('b',result.track+' · '+result.section),make('small',result.day));
    row.append(d,make('b',String(result.score)+(result.max_score?' / '+result.max_score:'')));results.append(row)}
  const notes=$('#reportnotes');notes.replaceChildren();for(const note of data.notes)notes.append(make('p',note,'muted'));
  const now=new Date();now.setDate(now.getDate()-((now.getDay()+6)%7));
  const currentMonday=[now.getFullYear(),String(now.getMonth()+1).padStart(2,'0'),String(now.getDate()).padStart(2,'0')].join('-');
  $('#reportnext').disabled=reportWeekStart>=currentMonday;
}
function moveReportWeek(delta){
  if(!reportWeekStart)return;
  const d=new Date(reportWeekStart+'T12:00:00');d.setDate(d.getDate()+delta*7);
  reportWeekStart=[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');refresh();
}
$('#reportprev').onclick=()=>moveReportWeek(-1);
$('#reportnext').onclick=()=>moveReportWeek(1);
$('#reportcurrent').onclick=()=>{reportWeekStart=null;refresh()};

async function loadIntegrations(){
 const [catalog,git]=await Promise.all([api('/api/v1/integrations'),api('/api/v1/integrations/git')]);
 await folderSyncStatus();
 await loadOAuth().catch(e=>{$('#oauth-message').textContent=e.message});
 await Promise.all([loadPublishEvents(),loadTelegramStatus()]);
 const list=$('#integrationlist');list.replaceChildren();
 for(const i of catalog){const row=make('div',undefined,'unified-row'),d=make('div');d.append(make('b',i.name),make('small',i.description));row.append(d,make('span',i.ready?'Доступно':'Не настроено','tag'));list.append(row)}
 const out=$('#gitrepositories');out.replaceChildren();
 if(git.error)out.append(make('p',git.error,'muted'));
 if(!git.repositories.length)out.append(make('p','Пока не настроено ни одного репозитория.','empty'));
 for(const repo of git.repositories){
  const row=make('div',undefined,'unified-row'),d=make('div');
  d.append(make('b',repo.name));
  if(repo.available){
   d.append(make('small',`Ветка: ${repo.branch} · изменённых отслеживаемых файлов: ${repo.modified_files}`));
   if(repo.latest_commit)d.append(make('small',`Последний коммит: ${repo.latest_commit.short_hash} · ${repo.latest_commit.subject} · ${repo.latest_commit.date}`));
  }else d.append(make('small',repo.error||'Недоступен'));
  row.append(d);out.append(row);
 }
 await loadPlugins();
}
$('#refreshgit').onclick=()=>loadIntegrations().catch(showError);

// Beta 6: installed JSON templates. No arbitrary extension code is loaded into the browser.
async function loadPlugins(){
 const data=await api('/api/v1/plugins');
 const out=$('#pluginlist');out.replaceChildren();
 if(!data.plugins.length)out.append(make('p','Расширения не установлены. Установи пример через терминал.','empty'));
 for(const plugin of data.plugins){
  const card=make('div',undefined,'plugin-card');
  const top=make('div',undefined,'unified-row'),info=make('div');
  info.append(make('b',plugin.name+' · '+plugin.version),make('small',plugin.description));
  top.append(info,make('span',plugin.enabled?'Включено':'Выключено','tag'));
  top.append(btn(plugin.enabled?'Отключить':'Включить',async()=>{
    await api('/api/v1/plugins/'+encodeURIComponent(plugin.id)+'/state','PUT',{enabled:!plugin.enabled});
    await loadPlugins();
  },false));
  card.append(top);
  if(plugin.enabled){
   const actions=make('div',undefined,'plugin-actions');
   for(const act of plugin.actions){
    const label=act.label+(act.kind==='task'?' · задача':' · заметка');
    actions.append(btn(label,async()=>{
      if(!confirm('Создать '+(act.kind==='task'?'задачу':'заметку')+' «'+act.title+'»?'))return;
      await api('/api/v1/plugins/'+encodeURIComponent(plugin.id)+'/actions/'+encodeURIComponent(act.id)+'/apply','POST');
      notice('Создана запись: '+act.title);
    },false));
   }
   card.append(actions);
  }
  out.append(card);
 }
 for(const item of data.invalid_files)out.append(make('p','Некорректный файл расширения: '+item,'muted'));
}
$('#refreshplugins').onclick=()=>loadPlugins().catch(showError);

// Beta 5: explicitly confirmed local calendar import. Never auto-import on file selection.
let icsCandidate=null;
$('#ics-file').onchange=()=>{icsCandidate=null;$('#ics-apply').hidden=true;$('#ics-status').textContent='Выбери «Предпросмотр», чтобы проверить события.';$('#ics-events').replaceChildren()};
$('#ics-preview').onclick=async()=>{
  const file=$('#ics-file').files[0];icsCandidate=null;$('#ics-apply').hidden=true;
  if(!file){$('#ics-status').textContent='Сначала выбери файл .ics';return}
  if(file.size>512*1024){$('#ics-status').textContent='Файл слишком большой (более 512 КБ)';return}
  const button=$('#ics-preview');button.disabled=true;
  try{
    const content=await file.text();const result=await api('/api/v1/integrations/calendar/ics/preview','POST',{content});
    icsCandidate=content;$('#ics-status').textContent=`Всего: ${result.total}, событий после раскрытия серий: ${result.valid}, серий: ${result.series||0}, пропущено: ${result.skipped}.`;
    const out=$('#ics-events');out.replaceChildren();
    for(const e of result.events){const row=make('div',undefined,'unified-row');row.append(make('b',e.title),make('small',`${formatLocal(e.start_at)} — ${formatLocal(e.end_at)}`));out.append(row)}
    for(const warning of result.warnings)out.append(make('p',warning,'muted'));
    $('#ics-apply').hidden=result.valid===0;
  }catch(e){$('#ics-status').textContent=e.message}finally{button.disabled=false}
};
$('#ics-apply').onclick=async()=>{
  if(!icsCandidate||!confirm('Импортировать распознанные события? Пересекающиеся и повторяющиеся записи будут пропущены.'))return;
  const button=$('#ics-apply');button.disabled=true;
  try{const result=await api('/api/v1/integrations/calendar/ics/import','POST',{content:icsCandidate});
    $('#ics-status').textContent=`Добавлено: ${result.imported}. Дубликатов: ${result.duplicates}. Конфликтов: ${result.conflicts}. Неподдерживаемых: ${result.unsupported}.`;
    icsCandidate=null;button.hidden=true;
  }catch(e){$('#ics-status').textContent=e.message}finally{button.disabled=false}
};

// Beta 8: opt-in private notes. Only metadata is listed; unlock never caches a password.
let vaultSelected=null;
function clearVaultDialog(){
  const d=$('#vault-view-dialog'), f=$('#vault-view-form');
  f.reset();$('#vault-opened').hidden=true;$('#vault-unlock').hidden=false;
  $('#vault-save').hidden=true;$('#vault-remove').hidden=true;
  $('#vault-view-error').hidden=true;vaultSelected=null;
}
function closeVaultDialog(){clearVaultDialog();$('#vault-view-dialog').close()}
$('#vault-close').onclick=closeVaultDialog;
$('#vault-view-dialog').addEventListener('close',clearVaultDialog);
async function loadVault(){
  const items=await api('/api/v1/vault/notes'), container=$('#vault-list');
  container.replaceChildren();
  if(!items.length){container.append(make('p','Приватных заметок пока нет.','empty'));return}
  for(const n of items){
    const row=make('div',undefined,'unified-row');
    const description=make('div');description.append(make('b',n.title));
    description.append(make('small','Зашифровано · '+new Date(n.updated_at).toLocaleDateString('ru-RU')));
    row.append(description,btn('Открыть',()=>{
      clearVaultDialog();vaultSelected=n;$('#vault-dialog-title').textContent=n.title;
      $('#vault-view-dialog').showModal();$('#vault-view-form').elements.password.focus();
    },false));
    container.append(row);
  }
}
$('#vault-create').onsubmit=async e=>{
  e.preventDefault();const f=e.currentTarget, submit=f.querySelector('[type=submit]');
  submit.disabled=true;$('#vault-create-error').hidden=true;
  try{
    await api('/api/v1/vault/notes','POST',{title:f.elements.title.value,content:f.elements.content.value,password:f.elements.password.value});
    f.reset();await loadVault();notice('Приватная заметка зашифрована. Не потеряй пароль.');
  }catch(err){showError(err,'#vault-create-error')}finally{f.elements.password.value='';submit.disabled=false}
};
$('#vault-view-form').onsubmit=async e=>{
  e.preventDefault();if(!vaultSelected)return;
  const f=e.currentTarget,b=$('#vault-unlock');b.disabled=true;$('#vault-view-error').hidden=true;
  try{
    const opened=await api('/api/v1/vault/notes/'+vaultSelected.id+'/open','POST',{password:f.elements.password.value});
    f.elements.content.value=opened.content;$('#vault-opened').hidden=false;$('#vault-unlock').hidden=true;
    $('#vault-save').hidden=false;$('#vault-remove').hidden=false;
  }catch(err){showError(err,'#vault-view-error')}finally{b.disabled=false}
};
$('#vault-save').onclick=async()=>{
  if(!vaultSelected)return;const f=$('#vault-view-form'),b=$('#vault-save');b.disabled=true;
  try{
    await api('/api/v1/vault/notes/'+vaultSelected.id,'PUT',{title:vaultSelected.title,content:f.elements.content.value,password:f.elements.password.value});
    closeVaultDialog();await loadVault();notice('Зашифрованные изменения сохранены.');
  }catch(err){showError(err,'#vault-view-error')}finally{b.disabled=false}
};
$('#vault-remove').onclick=async()=>{
  if(!vaultSelected||!confirm('Безвозвратно удалить приватную заметку «'+vaultSelected.title+'»?'))return;
  const f=$('#vault-view-form'),b=$('#vault-remove');b.disabled=true;
  try{
    await api('/api/v1/vault/notes/'+vaultSelected.id+'/delete','POST',{password:f.elements.password.value});
    closeVaultDialog();await loadVault();notice('Приватная заметка удалена.');
  }catch(err){showError(err,'#vault-view-error')}finally{b.disabled=false}
};

// On-demand housekeeping; no background CPU activity or automatic VACUUM.
async function showMaintenance(){
 const r=await api('/api/v1/maintenance/status');
 const mib=n=>(n/1024/1024).toFixed(2)+' МиБ';
 $('#maintenance-status').textContent='База: '+mib(r.database_bytes)+' · журнал: '+mib(r.wal_bytes)+' · свободно внутри базы: '+mib(r.estimated_reusable_bytes);
}
$('#maintenance-check').onclick=async()=>{try{await showMaintenance()}catch(err){showError(err)}};
$('#maintenance-run').onclick=async()=>{const b=$('#maintenance-run');b.disabled=true;try{await api('/api/v1/maintenance/optimize','POST');await showMaintenance();notice('Статистика планировщика SQLite обновлена.')}catch(err){showError(err)}finally{b.disabled=false}};


// Beta 10: opt-in offline, encrypted add-only transfer. Password is never stored.
let transferCandidate=null;
let transferConflictData=[];
$('#transfer-file').onchange=()=>{transferConflictData=[];$('#transfer-conflicts').replaceChildren();$('#transfer-resolve').hidden=true;transferCandidate=null;$('#transfer-apply').hidden=true;$('#transfer-summary').replaceChildren();$('#transfer-status').textContent=''};
function transferPasswordHeader(secret){
 const bytes=new TextEncoder().encode(secret);
 return btoa(Array.from(bytes,b=>String.fromCharCode(b)).join(''));
}
async function transferRequest(action,file,secret,resolutions=null){
 if(!secret||secret.length<12)throw Error('Пароль должен содержать не менее 12 символов.');
 if(!file||file.size>16*1024*1024+128)throw Error('Файл отсутствует или превышает 16 МиБ.');
 const headers={'Content-Type':'application/octet-stream','X-Personal-OS':'local-ui','X-Transfer-Password':transferPasswordHeader(secret)};
 if(resolutions)headers['X-Transfer-Resolutions']=transferPasswordHeader(JSON.stringify(resolutions));
 const response=await fetch('/api/v1/integrations/transfer/'+action,{method:'POST',headers,body:file});
 if(response.status===401)showLogin();
 if(!response.ok)throw Error('Не удалось прочитать пакет: проверь пароль, версию и целостность файла.');
 return response.json();
}
function showTransferConflicts(data){
 const root=$('#transfer-conflicts');root.replaceChildren();
 transferConflictData=data.conflict_items||[];
 $('#transfer-resolve').hidden=transferConflictData.length===0;
 if(!transferConflictData.length)return;
 root.append(make('h3','Конфликтующие записи — требуется твой выбор'));
 const lead=make('p','Входящие версии не применяются автоматически. Перед заменой проверь изменения.');lead.className='muted';root.append(lead);
 const labels={goals:'Цель',tasks:'Задача',notes:'Заметка'};
 for(const c of transferConflictData){
  const card=make('div');card.className='backup-panel';
  card.append(make('h4',(labels[c.section]||c.section)+': '+c.local_title));
  card.append(make('p','Локально: '+c.local_title+(c.local_excerpt?' — '+c.local_excerpt:'')));
  card.append(make('p','В пакете: '+c.incoming_title+(c.incoming_excerpt?' — '+c.incoming_excerpt:'')));
  const changes=make('p','Изменены поля: '+c.changed_fields.join(', '));changes.className='muted';card.append(changes);
  const pick=make('select');pick.dataset.record=c.section+':'+c.id;
  for(const [value,label] of [['skip','Не изменять'],['local','Оставить локальную'],['incoming','Принять версию из пакета']]){
   const o=make('option',label);o.value=value;pick.append(o);
  }
  const row=make('label','Решение:');row.append(pick);card.append(row);root.append(card);
 }
}
function transferSummary(data){
 const container=$('#transfer-summary');container.replaceChildren();
 const label={goals:'Цели',tasks:'Задачи',notes:'Заметки'};
 for(const [name,values] of Object.entries(data.sections)){
  const row=make('p');row.append(make('b',label[name]+': '),document.createTextNode(`новые ${values.new} · уже есть ${values.duplicates} · конфликты ${values.conflicts} · отсутствуют связи ${values.missing_links}`));container.append(row);
 }
}
$('#transfer-export-form').onsubmit=async e=>{
 e.preventDefault();const form=e.currentTarget, f=form.elements,b=form.querySelector('[type=submit]');
 if(f.password.value!==f.confirm.value){$('#transfer-status').textContent='Пароли не совпадают.';return}
 b.disabled=true;
 try{
  const response=await fetch('/api/v1/integrations/transfer/export',{method:'POST',headers:{'Content-Type':'application/json','X-Personal-OS':'local-ui'},body:JSON.stringify({password:f.password.value})});
  if(response.status===401)showLogin();
  if(!response.ok)throw Error('Не удалось экспортировать: слишком много данных или ошибка шифрования.');
  const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download='personal-os-transfer.postransfer';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  $('#transfer-status').textContent='Зашифрованный пакет подготовлен. Пароль необходим для его открытия на другом устройстве.';
 }catch(err){$('#transfer-status').textContent=err.message}finally{form.reset();b.disabled=false}
};
$('#transfer-preview').onclick=async()=>{
 const file=$('#transfer-file').files?.[0],secret=$('#transfer-password').value,b=$('#transfer-preview');
 transferCandidate=null;$('#transfer-apply').hidden=true;b.disabled=true;
 try{
  const r=await transferRequest('preview',file,secret);transferSummary(r);
  transferCandidate=file;$('#transfer-apply').hidden=r.added===0;
  showTransferConflicts(r);
  $('#transfer-status').textContent=`Предпросмотр: новые ${r.added}, конфликты ${r.conflicts}, дубликаты ${r.duplicates}. Данные пока не изменены.`;
 }catch(err){$('#transfer-status').textContent=err.message}finally{b.disabled=false}
};
$('#transfer-apply').onclick=async()=>{
 const file=$('#transfer-file').files?.[0],secret=$('#transfer-password').value;
 if(!transferCandidate||file!==transferCandidate)return;
 if(!confirm('Добавить отсутствующие записи из пакета? Существующие записи останутся без изменений.'))return;
 const b=$('#transfer-apply');b.disabled=true;
 try{
  const r=await transferRequest('import',file,secret);transferSummary(r);
  $('#transfer-status').textContent=`Добавлено: ${r.added}. Конфликты: ${r.conflicts}. Существующие записи не перезаписаны.`;
  transferCandidate=null;b.hidden=true;$('#transfer-resolve').hidden=true;$('#transfer-conflicts').replaceChildren();$('#transfer-password').value='';
 }catch(err){$('#transfer-status').textContent=err.message}finally{b.disabled=false}
};

// Beta 11: conflicts are opt-in, with a local-row fingerprint from preview.
$('#transfer-resolve').onclick=async()=>{
 const file=$('#transfer-file').files?.[0],secret=$('#transfer-password').value;
 if(!file||transferCandidate!==file)return;
 const selections=[];
 for(const c of transferConflictData){
  const select=Array.from($('#transfer-conflicts').querySelectorAll('select')).find(e=>e.dataset.record===c.section+':'+c.id);
  if(select && select.value!=='skip')selections.push({section:c.section,id:c.id,choice:select.value,expected_local_hash:c.expected_local_hash});
 }
 if(!selections.length){$('#transfer-status').textContent='Не выбрано ни одного решения.';return}
 if(!confirm('Применить решения? Выбор «Принять» перезапишет соответствующие локальные записи. Рекомендуется резервная копия.'))return;
 const b=$('#transfer-resolve');b.disabled=true;
 try{
  const r=await transferRequest('resolve',file,secret,selections);
  $('#transfer-status').textContent=`Обработано конфликтов: ${r.resolved}; заменено локальных записей: ${r.updated}. Повтори предпросмотр для нового состояния.`;
  transferCandidate=null;b.hidden=true;$('#transfer-apply').hidden=true;$('#transfer-conflicts').replaceChildren();$('#transfer-password').value='';
 }catch(err){$('#transfer-status').textContent=err.message+' Повтори предпросмотр.';transferCandidate=null;b.hidden=true;}
 finally{b.disabled=false}
};
async function folderSyncStatus(){
 try{
  const x=await api('/api/v1/integrations/folder-sync/status');
  $('#folder-sync-status').textContent=x.configured?`Настроено. Папка: ${x.folder}. Устройство: ${x.device_id}`:'Не настроено. Инструкции: README → Синхронизация через общую папку.';
  if($('#syncdashboardstatus'))$('#syncdashboardstatus').textContent=x.configured?'Общая папка настроена':'Не настроена';
  $('#folder-sync-run').disabled=!x.configured;
 }catch(err){$('#folder-sync-status').textContent=err.message;$('#folder-sync-run').disabled=true}
}
$('#folder-sync-check').onclick=folderSyncStatus;
$('#folder-sync-run').onclick=async()=>{
 const btn=$('#folder-sync-run');btn.disabled=true;
 try{
  const x=await api('/api/v1/integrations/folder-sync/run','POST',{});
  $('#folder-sync-result').textContent=`Устройств: ${x.peers}; добавлено: ${x.added}; конфликтов: ${x.conflicts}; пропущено из-за ошибок: ${x.errors.length}. Ничего не перезаписано.`;
 }catch(err){$('#folder-sync-result').textContent=err.message}
 finally{btn.disabled=false;await folderSyncStatus()}
};


// Personal OS 3.0 — briefing, independent workspaces, weekly proposal, graph.
async function loadBriefing(){
 const data=await api('/api/v1/workspace/briefing');
 if(page!=='dashboard')return;
 const root=$('#briefing-content');root.replaceChildren();
 const panel=make('div',undefined,'briefing-grid');
 for(const [label,value] of [['Активные',data.tasks.active],['Сегодня',data.tasks.due_today],['Просрочено',data.tasks.overdue],['Карточки',data.cards_due]]){
  const box=make('div',undefined,'briefing-metric');box.append(make('small',label),make('strong',String(value)));panel.append(box)
 }
 root.append(panel);
 const alerts=make('div',undefined,'briefing-alerts');
 for(const a of data.alerts)alerts.append(btn(a.label,()=>{document.querySelector(`nav button[data-page="${a.section}"]`)?.click()},false));
 if(data.alerts.length)root.append(alerts);
 const more=make('div',undefined,'briefing-next');
 const agenda=make('div');agenda.append(make('b','Ближайшее расписание'));
 for(const a of data.agenda.slice(0,3))agenda.append(make('small',formatLocal(a.start_at)+' · '+a.title));
 if(!data.agenda.length)agenda.append(make('small','Нет записей на сегодня'));
 const study=make('div');study.append(make('b','Учебные подсказки'));
 for(const r of data.study_attention.slice(0,3))study.append(make('small',r.track+' / '+r.section+': '+r.score+' / '+r.max_score));
 if(!data.study_attention.length)study.append(make('small','Добавь результаты, чтобы увидеть направления для повторения'));
 more.append(agenda,study);root.append(more);
}
$('#briefing-refresh').onclick=()=>loadBriefing().catch(showError);
async function loadWorkspaceSelect(){const r=await api('/api/v1/dashboard/workspaces');$('#workspace-select').value=r.active}
$('#workspace-select').onchange=async()=>{
 const picker=$('#workspace-select');picker.disabled=true;
 try{await api('/api/v1/dashboard/workspaces/'+picker.value+'/activate','POST',{});await refresh();notice('Профиль Dashboard переключён. У каждого профиля своё расположение виджетов.')}
 catch(e){showError(e)}finally{picker.disabled=false}
};
let suggestedWeek=[];
$('#plan-week').onclick=async()=>{
 const f=$('#planform').elements,b=$('#plan-week');b.disabled=true;
 $('#accept-week').disabled=true;suggestedWeek=[];
 try{
  const d=await api('/api/v1/planning/week-preview?'+new URLSearchParams({week_start:f.day.value||todayStr(),start:f.start.value,end:f.end.value}));
  suggestedWeek=d.blocks;const root=$('#week-preview');root.replaceChildren();
  root.append(make('p','Неделя с '+d.week_start+' · Не размещено задач: '+d.remaining_tasks,'muted'));
  for(const w of d.days){
   const row=make('div',undefined,'weekly-day');row.append(make('strong',w.day+' · '+w.blocks.length+' задач'));
   if(!w.blocks.length)row.append(make('small','Свободный день / недостаточно подходящих интервалов'));
   for(const task of w.blocks)row.append(make('small',formatLocal(task.start_at)+' · '+task.title));root.append(row);
  }
  $('#accept-week').disabled=!suggestedWeek.length;
 }catch(err){showError(err)}finally{b.disabled=false}
};
$('#accept-week').onclick=async()=>{
 if(!suggestedWeek.length||!confirm('Сохранить предложенные блоки на неделю? Фиксированные события не изменятся.'))return;
 const b=$('#accept-week');b.disabled=true;
 try{const r=await api('/api/v1/planning/accept','POST',{blocks:suggestedWeek.map(({task_id,start_at,end_at})=>({task_id,start_at,end_at}))});
  suggestedWeek=[];$('#week-preview').replaceChildren(make('p','Сохранено блоков: '+r.created));notice('Недельный план добавлен в календарь.');await renderSavedPlan()
 }catch(err){showError(err);$('#week-preview').append(make('p','План устарел или пересекается с другим событием. Получи новое предложение.','muted'))}
};
function renderKnowledgeGraph(graph,container){
 container.replaceChildren();
 const nodes=graph.nodes.slice(0,100),ids=new Set(nodes.map(n=>n.id)),links=graph.links.filter(e=>ids.has(e.from)&&ids.has(e.to)).slice(0,250);
 if(!nodes.length){container.append(make('p','Пока нет страниц.','empty'));return}
 const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
 svg.setAttribute('viewBox','0 0 680 380');svg.setAttribute('role','img');
 svg.setAttribute('aria-label','Граф связанных заметок');
 const degree=new Map(nodes.map(n=>[n.id,0]));
 for(const e of links){degree.set(e.from,degree.get(e.from)+1);degree.set(e.to,degree.get(e.to)+1)}
 const arranged=[...nodes].sort((a,b)=>degree.get(b.id)-degree.get(a.id));
 const coords=new Map();
 arranged.forEach((node,i)=>{const connected=degree.get(node.id)>0,ring=connected?Math.floor(i/18)+1:3;
  const ang=2*Math.PI*(i*0.61803398875%1),radius=Math.min(158,45+ring*34);
  coords.set(node.id,[340+Math.cos(ang)*radius*1.7,190+Math.sin(ang)*radius]);
 });
 const makeSVG=(tag,attrs)=>{const el=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,String(v));return el};
 for(const e of links){const a=coords.get(e.from),b=coords.get(e.to);
  svg.append(makeSVG('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],class:'graph-edge'}))
 }
 for(const node of arranged){
  const [x,y]=coords.get(node.id),isConnected=degree.get(node.id)>0;
  const c=makeSVG('circle',{cx:x,cy:y,r:Math.min(11,5+degree.get(node.id)),class:'graph-node',tabindex:0,role:'button','aria-label':'Открыть '+node.title});
  const title=makeSVG('title',{});title.textContent=node.title;c.append(title);
  const open=async()=>{const item=await api('/api/v1/knowledge/pages/'+node.id);await viewKB(item)};
  c.addEventListener('click',()=>open().catch(showError));
  c.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open().catch(showError)}});
  svg.append(c);
  if((isConnected||arranged.length<16)&&arranged.length<=50){
   const label=makeSVG('text',{x:x+10,y:y-8,class:'graph-label'});label.textContent=node.title.slice(0,24);svg.append(label)
  }
 }
 container.append(svg);
 container.append(make('p',`Страниц: ${graph.nodes.length}, связей: ${graph.links.length}. На графе показано до 100 страниц.`,'muted'));
}
// Local display preferences; no user data leaves the browser.
function setDensity(choice){document.body.classList.toggle('density-compact',choice==='compact');$('#density').value=choice;try{localStorage.setItem('personal-os-density',choice)}catch{}}
let initialDensity='comfortable';try{if(localStorage.getItem('personal-os-density')==='compact')initialDensity='compact'}catch{}
setDensity(initialDensity);
$('#density').onchange=()=>setDensity($('#density').value);
$('#menu-toggle').onclick=()=>{const open=document.body.classList.toggle('menu-open');$('#menu-toggle').setAttribute('aria-expanded',String(open))};

async function loadStudySuggestions(){
 const data=await api('/api/v1/workspace/study-suggestions');
 const root=$('#study-suggestions');root.replaceChildren();
 if(!data.items.length){root.append(make('p','Пока нет результатов пробников.','muted'));$('#study-create').disabled=true;return}
 for(const item of data.items){
  const label=make('label',undefined,'study-suggestion');const check=make('input');check.type='checkbox';check.value=item.key;
  const text=make('span');text.append(make('b',item.title),make('small',item.detail));label.append(check,text);root.append(label);
 }
 $('#study-create').disabled=false;
}
$('#study-create').onclick=async()=>{
 const keys=Array.from($('#study-suggestions').querySelectorAll('input:checked')).map(el=>el.value);
 if(!keys.length){notice('Отметь хотя бы одну рекомендацию.');return}
 if(!confirm(`Создать задачи для ${keys.length} рекомендаций?`))return;
 const b=$('#study-create');b.disabled=true;
 try{const r=await api('/api/v1/workspace/study-suggestions/accept','POST',{keys});
  notice(`Создано задач: ${r.created}. Уже существовали: ${r.skipped_existing}.`);await loadStudySuggestions()
 }catch(e){showError(e)}finally{b.disabled=false}
};

// Read-only local notification center, refreshed only when opened.
$('#notifications-button').onclick=async()=>{
 const dialog=$('#notifications-dialog'),out=$('#notification-list');out.replaceChildren(make('p','Проверка…','muted'));dialog.showModal();
 try{const r=await api('/api/v1/workspace/briefing');out.replaceChildren();
  if(!r.alerts.length)out.append(make('p','Срочных уведомлений нет.','empty'));
  for(const n of r.alerts){out.append(btn(n.label,()=>{
   dialog.close();document.querySelector(`nav button[data-page="${n.section}"]`)?.click()
  },false))}
 }catch(e){out.replaceChildren(make('p',e.message,'muted'))}
};
// Local-only accent preset. Syncing preferences is intentionally opt-in in the future.
function setAccent(value){
 const safe=['blue','violet','teal'].includes(value)?value:'blue';
 document.documentElement.dataset.accent=safe;$('#accent-select').value=safe;
 try{localStorage.setItem('personal-os-accent',safe)}catch{}
}
let initialAccent='blue';try{initialAccent=localStorage.getItem('personal-os-accent')||'blue'}catch{}
setAccent(initialAccent);
$('#accent-select').onchange=()=>setAccent($('#accent-select').value);


// v3.1: explicit, read-only OAuth connections. Provider tokens never enter the DOM.
const oauthNames={calendar:'Google Calendar — чтение',drive:'Google Drive — чтение',github:'GitHub — чтение',calendar_publish:'Google Calendar — публикация',drive_backup:'Google Drive — резервные копии'};
async function loadOAuth(){
 const data=await api('/api/v1/integrations/oauth/status'),out=$('#oauth-connectors');out.replaceChildren();
 for(const provider of data.providers){
  const card=make('div',undefined,'unified-row'),text=make('div');
  text.append(make('b',oauthNames[provider.id]),make('small',provider.connected?(provider.id==='calendar_publish'||provider.id==='drive_backup'?'Подключён · запись только после подтверждения':'Подключён · только чтение'):provider.configured?'Готов к подключению':'Не настроены OAuth Client ID/Secret'));
  card.append(text);
  if(provider.connected){
   if(provider.id!=='calendar_publish')card.append(btn('Показать записи',async()=>{
    const results=await api('/api/v1/integrations/oauth/'+provider.id+'/items');
    const view=$('#oauth-entries');view.replaceChildren(make('h3',oauthNames[provider.id]));
    if(!results.items.length)view.append(make('p','Нет доступных записей.','muted'));
    for(const item of results.items){const r=make('div',undefined,'unified-row');r.append(make('b',item.title));
     if(item.start)r.append(make('small',item.start));if(item.type)r.append(make('small',item.type));
     if(item.url){const a=make('a','Открыть на GitHub');a.href=item.url;a.target='_blank';a.rel='noopener noreferrer';r.append(a)}
     if(provider.id==='github'&&item.title&&item.title.includes('/')){
       r.append(btn('Issues / PR',async()=>{
         const found=await api('/api/v1/integrations/github/repo-items?repo='+encodeURIComponent(item.title));
         const box=$('#oauth-entries');box.replaceChildren(make('h3',found.repository+' · Issues / PR'));
         if(!found.items.length)box.append(make('p','Нет открытых задач','muted'));
         for(const issue of found.items){const link=make('a',`#${issue.number} ${issue.title} · ${issue.kind}`);
          link.href=issue.url;link.target='_blank';link.rel='noopener noreferrer';
          const row=make('div',undefined,'unified-row');row.append(link);box.append(row)}
       },false));
     }
     view.append(r);
    }
   },false));
   card.append(btn('Отключить',async()=>{await api('/api/v1/integrations/oauth/'+provider.id+'/disconnect','POST');await loadOAuth();$('#oauth-entries').replaceChildren()},false));
  }else{
   const start=btn('Подключить',async()=>{const result=await api('/api/v1/integrations/oauth/'+provider.id+'/start','POST');
    // Only allow the fixed, expected provider authorization URLs.
    const allowed=provider.id==='github'?'https://github.com/login/oauth/authorize':'https://accounts.google.com/o/oauth2/v2/auth';
    if(!result.authorization_url.startsWith(allowed+'?'))throw Error('Неожиданный адрес подключения');
    location.assign(result.authorization_url);
   },false);start.disabled=!provider.configured;card.append(start);
  }
  out.append(card);
 }
}

// v3.1: extended portability uses a separate versioned package. v1 remains unchanged.
let extendedCandidate=null;
$('#extended-file').onchange=()=>{extendedCandidate=null;$('#extended-apply').hidden=true;$('#extended-status').textContent='Выбери предпросмотр';$('#extended-summary').replaceChildren()};
$('#extended-export-form').onsubmit=async e=>{
 e.preventDefault();const f=e.currentTarget,b=f.querySelector('button');
 if(f.elements.password.value!==f.elements.confirm.value){$('#extended-status').textContent='Пароли не совпадают';return}
 b.disabled=true;
 try{
  const res=await fetch('/api/v1/integrations/transfer-extended/export',{method:'POST',headers:{'Content-Type':'application/json','X-Personal-OS':'local-ui'},body:JSON.stringify({password:f.elements.password.value})});
  if(!res.ok)throw Error('Не удалось экспортировать расширенный пакет');
  const url=URL.createObjectURL(await res.blob()),a=make('a');a.href=url;a.download='personal-os-extended.postransfer';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  $('#extended-status').textContent='Пакет сохранён. Для открытия нужен пароль.';
 }catch(err){$('#extended-status').textContent=err.message}
 finally{f.reset();b.disabled=false}
};
async function extendedRequest(type){
 const file=$('#extended-file').files?.[0],pass=$('#extended-password').value;
 if(!file||file.size>20*1024*1024+128||pass.length<12)throw Error('Укажи файл не более 20 МиБ и пароль от 12 символов');
 const r=await fetch('/api/v1/integrations/transfer-extended/'+type,{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Personal-OS':'local-ui','X-Transfer-Password':btoa(unescape(encodeURIComponent(pass)))},body:await file.arrayBuffer()});
 if(!r.ok)throw Error('Не удалось открыть пакет: пароль неверен или файл повреждён');
 return r.json();
}
function showExtendedSummary(data){const out=$('#extended-summary');out.replaceChildren();
 const names={goals:'Цели',tasks:'Задачи',notes:'Заметки',projects:'Проекты',work_items:'Работа над проектами',milestones:'Этапы',habits:'Привычки',habit_entries:'Отметки'};
 for(const [key,metrics] of Object.entries(data.sections))out.append(make('p',`${names[key]||key}: новые ${metrics.new}, дубликаты ${metrics.duplicates}, конфликты ${metrics.conflicts}, нет связей ${metrics.missing_links}`));
}
$('#extended-preview').onclick=async()=>{const b=$('#extended-preview');b.disabled=true;extendedCandidate=null;$('#extended-apply').hidden=true;
 try{const r=await extendedRequest('preview');showExtendedSummary(r);extendedCandidate=$('#extended-file').files?.[0];$('#extended-apply').hidden=!r.added;
 $('#extended-status').textContent=`Предпросмотр: новые ${r.added}, конфликты ${r.conflicts}. Данные не изменены.`}
 catch(e){$('#extended-status').textContent=e.message}finally{b.disabled=false}
};
$('#extended-apply').onclick=async()=>{if(!extendedCandidate||extendedCandidate!==$('#extended-file').files?.[0]||!confirm('Импортировать новые записи? Существующие не будут заменены.'))return;
 const b=$('#extended-apply');b.disabled=true;
 try{const r=await extendedRequest('import');showExtendedSummary(r);$('#extended-status').textContent=`Добавлено ${r.added}. Конфликтов ${r.conflicts}.`;extendedCandidate=null;b.hidden=true;$('#extended-password').value=''}
 catch(e){$('#extended-status').textContent=e.message}finally{b.disabled=false}
};

$('#folder-sync-extended-run').onclick=async()=>{
 if(!confirm('Запустить расширенный зашифрованный обмен? Он добавляет записи, но не перезаписывает и не удаляет существующие.'))return;
 const b=$('#folder-sync-extended-run');b.disabled=true;
 try{const r=await api('/api/v1/integrations/folder-sync-extended/run','POST');
  $('#folder-sync-result').textContent=`Расширенный обмен: новых ${r.added}, конфликтов ${r.conflicts}, ошибок ${r.errors.length}.`;
 }catch(e){$('#folder-sync-result').textContent=e.message}finally{b.disabled=false}
};

$('#performance-check').onclick=async()=>{const b=$('#performance-check');b.disabled=true;
 try{const r=await api('/api/v1/performance');const out=$('#performance-report');
 const top=r.routes.slice(0,4).map(x=>`${x.route}: p95 ${x.p95_ms} мс (${x.count} измерений)`);
 out.textContent=`Всего ${r.sample_count} локальных измерений за текущий запуск. ${top.join(' · ')||'Недостаточно запросов для анализа.'}`;
 }catch(e){$('#performance-report').textContent=e.message}finally{b.disabled=false}
};

// v3.2: one-time Google Calendar import from read-only OAuth (no remote writes).
let googleCalendarTicket=null;
$('#google-import-preview').onclick=async()=>{
 const b=$('#google-import-preview');b.disabled=true;googleCalendarTicket=null;$('#google-import-apply').hidden=true;
 try{
  const d=await api('/api/v1/integrations/google-calendar/preview','POST',{});
  googleCalendarTicket=d.ticket;
  const x=$('#google-import-summary');x.replaceChildren();
  for(const item of d.items.slice(0,40)){
   const row=make('div',undefined,'unified-row');row.append(make('b',item.title),make('small',item.start_at+' · '+item.status));x.append(row);
  }
  $('#google-import-status').textContent=`Новые ${d.summary.new}; совпадения ${d.summary.duplicate}; изменённые ${d.summary.changed}; занятое время ${d.summary.occupied}; некорректные пропущены ${d.skipped}.`;
  $('#google-import-apply').hidden=!d.summary.new;
 }catch(err){$('#google-import-status').textContent=err.message}finally{b.disabled=false}
};
$('#google-import-apply').onclick=async()=>{
 if(!googleCalendarTicket||!confirm('Добавить новые события Google Calendar? Уже существующие события не изменятся.'))return;
 const b=$('#google-import-apply');b.disabled=true;
 try{
  const r=await api('/api/v1/integrations/google-calendar/import','POST',{ticket:googleCalendarTicket});
  $('#google-import-status').textContent=`Добавлено ${r.added}; пропущено ${r.duplicate+r.changed+r.occupied}.`;
  googleCalendarTicket=null;b.hidden=true;
 }catch(err){$('#google-import-status').textContent=err.message}finally{b.disabled=false}
};

let completeCandidate=null;
$('#complete-file').onchange=()=>{completeCandidate=null;$('#complete-apply').hidden=true;$('#complete-status').textContent='Сначала выполни предпросмотр';$('#complete-summary').replaceChildren()};
$('#complete-export-form').onsubmit=async event=>{
 event.preventDefault();const form=event.currentTarget,button=form.querySelector('button');
 if(form.elements.password.value!==form.elements.confirm.value){$('#complete-status').textContent='Пароли не совпадают';return}
 button.disabled=true;
 try{
  const res=await fetch('/api/v1/integrations/transfer-complete/export',{method:'POST',headers:{'Content-Type':'application/json','X-Personal-OS':'local-ui'},
      body:JSON.stringify({password:form.elements.password.value,include_finance:form.elements.finance.checked})});
  if(!res.ok)throw Error('Ошибка создания пакета');
  const blob=await res.blob(),url=URL.createObjectURL(blob),link=make('a');link.href=url;link.download='personal-os-complete.potransfer';
  document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  $('#complete-status').textContent='Зашифрованный пакет создан. Пароль потребуется при импорте.';
 }catch(err){$('#complete-status').textContent=err.message}finally{button.disabled=false;form.reset()}
};
async function completeRequest(action){
 const file=$('#complete-file').files?.[0],password=$('#complete-password').value;
 if(!file||file.size>24*1024*1024+128||password.length<12)throw Error('Выбери файл до 24 МиБ и пароль длиной от 12 символов');
 const r=await fetch('/api/v1/integrations/transfer-complete/'+action,{method:'POST',
  headers:{'Content-Type':'application/octet-stream','X-Personal-OS':'local-ui','X-Transfer-Password':btoa(unescape(encodeURIComponent(password)))},
  body:await file.arrayBuffer()});
 if(!r.ok)throw Error('Не удалось открыть пакет или применить данные');return r.json();
}
function showCompleteSummary(data){
 const x=$('#complete-summary');x.replaceChildren();
 for(const [section,counts] of Object.entries(data.sections)){
  if(counts.new||counts.conflicts||counts.missing_links)x.append(make('p',`${section}: новые ${counts.new}, конфликты ${counts.conflicts}, отсутствующие связи ${counts.missing_links}`));
 }
}
$('#complete-preview').onclick=async()=>{
 const b=$('#complete-preview');b.disabled=true;completeCandidate=null;$('#complete-apply').hidden=true;
 try{
  const d=await completeRequest('preview');completeCandidate=$('#complete-file').files?.[0];
  showCompleteSummary(d);$('#complete-status').textContent=`Предпросмотр: ${d.added} новых, ${d.duplicates} дубликатов, ${d.conflicts} конфликтов. Ничего не изменено.`;
  $('#complete-apply').hidden=!d.added;
 }catch(err){$('#complete-status').textContent=err.message}finally{b.disabled=false}
};
$('#complete-apply').onclick=async()=>{
 if(!completeCandidate||completeCandidate!==$('#complete-file').files?.[0]||!confirm('Добавить новые записи? Существующие записи и удаления останутся без изменений.'))return;
 const b=$('#complete-apply');b.disabled=true;
 try{
  const d=await completeRequest('import');showCompleteSummary(d);
  $('#complete-status').textContent=`Импортировано ${d.added}; конфликтов ${d.conflicts}; пропущено без связей ${d.missing_links}.`;
  completeCandidate=null;b.hidden=true;$('#complete-password').value='';
 }catch(err){$('#complete-status').textContent=err.message}finally{b.disabled=false}
};

$('#folder-sync-complete-run').onclick=async()=>{
 if(!confirm('Выполнить расширенный обмен v3? Он добавляет записи, но не изменяет и не удаляет существующие. Финансы не передаются.'))return;
 const b=$('#folder-sync-complete-run');b.disabled=true;
 try{
  const r=await api('/api/v1/integrations/folder-sync-complete/run','POST',{});
  $('#folder-sync-result').textContent=`Обмен v3: устройств ${r.peers}; добавлено ${r.added}; конфликты ${r.conflicts}; ошибки ${r.errors.length}.`;
 }catch(e){$('#folder-sync-result').textContent=e.message}finally{b.disabled=false}
};


// 3.3: remote write actions are separate, opt-in and always confirmation-bound.
let publishTicket=null;
async function loadPublishEvents(){
 const select=$('#google-publish-event');if(!select)return;
 const entries=await api('/api/v1/calendar?limit=100');select.replaceChildren(new Option('Выбери событие…',''));
 for(const e of entries)select.add(new Option(`${e.title} · ${e.start_at.slice(0,16)}`,e.id));
}
$('#google-publish-preview').onclick=async()=>{
 publishTicket=null;$('#google-publish-confirm').hidden=true;
 const id=$('#google-publish-event').value;
 if(!id){$('#google-publish-status').textContent='Сначала выбери локальное событие';return}
 try{const result=await api('/api/v1/integrations/calendar-publish/preview','POST',{event_id:id});
  publishTicket=result.ticket;$('#google-publish-status').textContent=`В Google будет отправлено: ${result.title}, ${result.start} — ${result.end}. ${result.warning}`;
  $('#google-publish-confirm').hidden=false;
 }catch(e){$('#google-publish-status').textContent=e.message}
};
$('#google-publish-event').onchange=()=>{publishTicket=null;$('#google-publish-confirm').hidden=true};
$('#google-publish-confirm').onclick=async()=>{
 if(!publishTicket)return;
 const ticket=publishTicket;publishTicket=null;$('#google-publish-confirm').hidden=true;
 try{const r=await api('/api/v1/integrations/calendar-publish/confirm','POST',{ticket});
   $('#google-publish-status').textContent=r.published?'Событие отправлено в Google Calendar.':'Это событие уже есть в Google Calendar.';
 }catch(e){$('#google-publish-status').textContent=e.message}
};

$('#drive-backup-form').onsubmit=async e=>{
 e.preventDefault();const f=e.currentTarget,p=f.elements.password.value;
 const send=f.querySelector('button[type=submit]');send.disabled=true;
 try{const r=await api('/api/v1/integrations/drive-backup/upload','POST',{password:p});
   $('#drive-backup-status').textContent='Зашифрованная копия отправлена: '+r.name;
   await refreshDriveBackups();
 }catch(err){$('#drive-backup-status').textContent=err.message}
 finally{f.elements.password.value='';send.disabled=false}
};
async function refreshDriveBackups(){
 const out=$('#drive-backup-list');out.replaceChildren();
 const results=await api('/api/v1/integrations/drive-backup/files');
 if(!results.items.length){out.append(make('p','Нет резервных копий в Drive','muted'));return}
 for(const item of results.items){
  const row=make('div',undefined,'unified-row'),label=make('div');
  label.append(make('b',item.name),make('small','Размер: '+item.size+' байт'));
  const b=btn('Проверить и скачать',async()=>{
   const password=$('#drive-backup-form').elements.password.value;
   if(password.length<12)throw Error('Для скачивания введи пароль в поле выше');
   const result=await api('/api/v1/integrations/drive-backup/download','POST',{file_id:item.id,password});
   $('#drive-backup-form').elements.password.value='';
   $('#drive-backup-status').textContent='Проверенная копия сохранена локально: '+result.name+'; рабочая база не менялась.';
  },false);
  row.append(label,b);out.append(row);
 }
}
$('#drive-backup-refresh').onclick=()=>refreshDriveBackups().catch(e=>{$('#drive-backup-status').textContent=e.message});

async function loadTelegramStatus(){
 const r=await api('/api/v1/integrations/telegram/status');
 $('#telegram-status').textContent=r.configured?'Бот настроен. Отправка только по нажатию.':'Укажи токен бота и chat ID в переменных окружения.';
 $('#telegram-test').disabled=!r.configured;$('#telegram-digest').disabled=!r.configured;
}
$('#telegram-test').onclick=async()=>{
 try{await api('/api/v1/integrations/telegram/test','POST',{});$('#telegram-status').textContent='Тестовое сообщение отправлено';}
 catch(e){$('#telegram-status').textContent=e.message}
};
$('#telegram-digest').onclick=async()=>{
 try{const r=await api('/api/v1/integrations/telegram/digest','POST',{});
 $('#telegram-status').textContent=`Отправлено: задач со сроком до сегодня ${r.tasks_due}, карточек ${r.cards_due}.`;
 }catch(e){$('#telegram-status').textContent=e.message}
};
