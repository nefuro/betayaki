import * as prefs from './prefs.js';
import {panelDivider} from './divider.js';
import {comparisonArrangement, positionLabel} from './player-position.js';
import {t} from './i18n.js';
import {segmentName} from './timeline.js';
import {alignTags} from './comparison-diff.js';
import {button, el, toast} from './ui.js';

export function diffPanel(rows) {
  const root=el('div',null,'diff-panel'), content=el('section',null,'diff-content');
  const title=t('differences')+' ('+rows.filter(r=>r.differs).length+')';
  const toggle=button(title,()=>{const open=root.classList.toggle('expanded'); toggle.setAttribute('aria-expanded',String(open));});
  toggle.className='diff-toggle'; toggle.setAttribute('aria-expanded','false');
  const unchanged=el('input'); unchanged.type='checkbox'; unchanged.checked=prefs.get('showUnchangedDiffFields');
  const label=el('label'); label.append(unchanged,' ',t('showUnchangedDiffFields'));
  const heading=el('div',null,'diff-heading');
  const copy=button(t('copyDifferences'),async()=>{
    try { await navigator.clipboard.writeText([title,t('underReview')+' / '+t('compared'),...copyLines].join('\n')); toast(t('copied')); }
    catch { toast(t('copyFailed')); }
  });
  heading.append(el('strong',title),label,copy); content.setAttribute('aria-label',title);
  const sides=el('div',null,'diff-sides');
  const left=el('strong'),right=el('strong');
  left.append(positionLabel('a','side'),' ',t('underReview')); right.append(positionLabel('b','side'),' ',t('compared')); sides.append(left,right);
  const body=el('div',null,'diff-grid'); let copyLines=[];
  function render(){
    body.replaceChildren(); copyLines=[]; let section,segment;
    for(const row of rows){
      if(!row.differs&&!unchanged.checked) continue;
      if(row.section!==section){section=row.section; const h=el('h3',t(section==='prompt'?'sharedPrompt':section),'diff-span'); body.append(h); if(row.differs)copyLines.push(h.textContent);}
      if(row.segment&&row.segment.idx!==segment){const {idx,start_s,end_s}=row.segment;segment=idx;body.append(el('h4',segmentName(idx)+' ? '+(start_s??'?')+'?'+(end_s??'?')+' s','diff-span'));}
      const field=el('div',null,'diff-field'); body.append(field); field.append(el('strong',row.field??row.label));
      if(row.tags){
        const aligned=alignTags(row.left,row.right);
        for(const [l,r] of aligned){for(const [cell,side] of [[l,0],[r,1]]){const mark=cell?.mark;const prefix=mark==='del'?'? ':mark==='add'?'+ ':mark==='move'?'? ':'';const text=cell?prefix+cell.text:'';const cls=mark==='del'?'diff-del':mark==='add'?'diff-add':mark==='move'?'diff-move':'';field.append(el('div',text,'diff-cell '+(side?'right':'left')+' '+cls));} }
        if(row.differs) for(const side of row.tags) {const changed=side.filter(x=>x.mark); if(changed.length)copyLines.push(changed.map(x=>x.text).join(', '));}
      } else {
        const l=row.left??'?',r=row.right??'?';field.append(el('div',(row.differs?'? ':'')+l,'diff-cell left '+(row.differs?'diff-del':'')),el('div',(row.differs?'+ ':'')+r,'diff-cell right '+(row.differs?'diff-add':'')));
        if(row.differs){copyLines.push(row.label+': '+(row.left??''));copyLines.push(row.label+': '+(row.right??''));}
      }
    }
    if(!body.children.length)body.append(el('p',t('noPanelDifferences'),'diff-span'));
  }
  unchanged.onchange=()=>{prefs.set('showUnchangedDiffFields',unchanged.checked);render();};
  prefs.subscribe('showUnchangedDiffFields',value=>{unchanged.checked=value;render();}); render();
  content.append(heading,sides,body); root.append(toggle,content); return root;
}

export function comparisonLayout(area, sides, panel, items, players, signal) {
  const gap = 6;
  const dividers = [];
  const sizes = {};
  let previous, lastMode, pending;
  function schedule() {
    if (pending == null) pending = requestAnimationFrame(() => {
      pending = null;
      arrange();
    });
  }
  function arrange() {
    const width = area.clientWidth, height = area.clientHeight;
    if (!width || !height || sizes.x == null || sizes.y == null) return;
    const mode = prefs.get('compareArrangement');
    const ratios = items.map((item, i) => item.width > 0 && item.height > 0
      ? item.width / item.height : players[i].videoWidth / players[i].videoHeight || 1);
    const playerGap = parseFloat(getComputedStyle(sides).gap);
    const stackCollapsed = width < 450, pairCollapsed = height < 450;
    const buttonHeight = stackCollapsed || pairCollapsed ? railButtonHeight() : 0;
    const areas = {
      stacked: {width: width - (stackCollapsed ? 0 : sizes.x + gap),
        height: height - (stackCollapsed ? buttonHeight : 0), gap: playerGap},
      'side-by-side': {width, height: height - (pairCollapsed ? buttonHeight : sizes.y + gap), gap: playerGap},
    };
    previous = comparisonArrangement(mode, ratios, areas, lastMode === mode ? previous : null);
    lastMode = mode;
    const pair = previous === 'side-by-side';
    const collapsed = pair ? pairCollapsed : stackCollapsed;
    area.classList.toggle('collapsed', collapsed);
    sides.classList.toggle('portrait-pair', pair);
    dividers[0].hidden = collapsed || pair;
    dividers[1].hidden = collapsed || !pair;
  }
  // Measure the collapsed button at the actual rail width before choosing a candidate.
  function railButtonHeight() {
    const toggle = panel.querySelector('.diff-toggle');
    toggle.style.display = 'block';
    const height = toggle.offsetHeight;
    toggle.style.removeProperty('display');
    return height;
  }
  for (const axis of ['x', 'y']) {
    const horizontal = axis === 'x';
    const extent = () => horizontal ? area.clientWidth : area.clientHeight;
    const divider = panelDivider(area, signal, {
      axis, side: horizontal ? 'left' : 'bottom', min: 120,
      storageKey: horizontal ? 'diffPanelWidth' : 'diffPanelHeight',
      property: horizontal ? '--diff-width' : '--diff-height',
      initial: () => extent() * 0.4, maximum: () => extent() * 0.6 - gap,
      onSize: value => { sizes[axis] = value; schedule(); },
    });
    dividers.push(divider);
    area.append(divider);
  }
  prefs.subscribe('compareArrangement', schedule, signal);
  players.forEach(video => video.addEventListener('loadedmetadata', schedule, {signal}));
  signal.addEventListener('abort', () => {
    cancelAnimationFrame(pending);
    dividers.forEach(node => node.remove());
    area.classList.remove('collapsed');
  }, {once: true});
}
