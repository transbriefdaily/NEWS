(() => {
  'use strict';
  const parse=(id)=>{try{return JSON.parse(document.getElementById(id)?.textContent||'[]')}catch(_){return[]}};
  const tracks=parse('playlist-data'), briefTracks=parse('brief-data');
  const player=document.getElementById('player'),toggleBtn=document.getElementById('player-toggle'),
    titleEl=document.getElementById('player-title'),metaEl=document.getElementById('player-meta'),
    progressEl=document.getElementById('player-progress'),speedBtn=document.getElementById('player-speed'),
    langBtn=document.getElementById('player-lang'),jumpSel=document.getElementById('player-jump');
  const speeds=[1,1.15,1.3,0.9],EN_RATE_FACTOR=0.75;
  let speedIndex=Math.max(0,speeds.indexOf(Number(localStorage.getItem('tb-speed'))||1));
  let lang=localStorage.getItem('tb-lang')||'zh',queue=[],pos=-1,playing=false,paused=false,generation=0;
  if(speedBtn)speedBtn.textContent=`${speeds[speedIndex]}×`;
  const voiceScore=(v,l)=>{const lang=(v.lang||'').toLowerCase().replace('_','-'),name=(v.name||'').toLowerCase();let s=0;
    if(l==='zh'){if(lang==='zh-tw')s+=100;else if(lang.startsWith('zh-tw'))s+=90;else if(lang==='zh-hant'||lang.startsWith('zh-hant'))s+=60;else if(lang.startsWith('zh'))s+=10;else return -1;
      if(/taiwan|臺灣|台灣|mei-jia|meijia|美佳|yating|雅婷|hanhan|涵涵|zhiwei|志偉/.test(name))s+=50;
      if(/zh-cn|china|mainland|中國大陸|普通话|tingting|婷婷|xiaoxiao|晓晓|yunyang|云扬/.test(lang+' '+name))s-=80;}
    else{if(lang==='en-us')s+=100;else if(lang.startsWith('en'))s+=50;else return -1;}
    if(v.localService)s+=20;if(v.default)s+=5;return s;};
  const voiceFor=(l)=>{const vs=window.speechSynthesis?.getVoices()||[];return vs.map(v=>[voiceScore(v,l),v]).filter(x=>x[0]>=0).sort((a,b)=>b[0]-a[0])[0]?.[1];};
  if('speechSynthesis' in window)window.speechSynthesis.onvoiceschanged=()=>{};
  function show(item){
    if(!player)return;player.hidden=false;document.body.classList.add('has-player');
    titleEl.textContent=lang==='zh'?item.title:item.titleEn;
    metaEl.textContent=`${item.region||''} · ${pos+1}/${queue.length}`;
    if(toggleBtn)toggleBtn.textContent=paused?'▶':'⏸';
    if(langBtn)langBtn.textContent=lang==='zh'?'EN':'中文';
    if(progressEl)progressEl.value=String(queue.length?((pos+1)/queue.length)*100:0);
  }
  function speakCurrent(){
    const item=queue[pos];if(!item){playing=false;paused=false;if(toggleBtn)toggleBtn.textContent='▶';if(metaEl)metaEl.textContent='本版播放完成';return;}
    if(!('speechSynthesis' in window)){if(metaEl)metaEl.textContent='此瀏覽器不支援語音播放';return;}
    const gen=++generation;window.speechSynthesis.cancel();
    const utter=new SpeechSynthesisUtterance(lang==='zh'?item.zhText:item.enText);
    utter.lang=lang==='zh'?'zh-TW':'en-US';
    utter.rate=speeds[speedIndex]*(lang==='en'?EN_RATE_FACTOR:1);
    const voice=voiceFor(lang);if(voice)utter.voice=voice;
    utter.onend=()=>{if(gen!==generation||paused)return;pos+=1;speakCurrent();};
    utter.onerror=(e)=>{if(gen!==generation||paused||e.error==='canceled'||e.error==='interrupted')return;pos+=1;speakCurrent();};
    playing=true;paused=false;show(item);window.speechSynthesis.speak(utter);
  }
  function playQueue(items,start,language){
    if(!items.length)return;lang=language||lang;localStorage.setItem('tb-lang',lang);
    queue=items;pos=Math.max(0,Math.min(start,items.length-1));speakCurrent();
  }
  const playTrack=(index,language,end)=>playQueue(tracks.slice(index,end??tracks.length),0,language);
  toggleBtn?.addEventListener('click',()=>{
    if(!queue.length){playTrack(0,lang);return;}
    if(!('speechSynthesis' in window))return;
    if(paused){paused=false;window.speechSynthesis.resume();show(queue[pos]);}
    else if(playing){paused=true;window.speechSynthesis.pause();show(queue[pos]);}
    else speakCurrent();
  });
  if(jumpSel){tracks.forEach((t,i)=>{const o=document.createElement('option');o.value=String(i);o.textContent=`跳到第${i+1}則`;jumpSel.appendChild(o);});
    jumpSel.addEventListener('change',()=>playTrack(Number(jumpSel.value),lang));}
  document.getElementById('player-prev')?.addEventListener('click',()=>{if(pos>0){pos-=1;speakCurrent();}});
  document.getElementById('player-next')?.addEventListener('click',()=>{if(pos<queue.length-1){pos+=1;speakCurrent();}});
  speedBtn?.addEventListener('click',()=>{speedIndex=(speedIndex+1)%speeds.length;speedBtn.textContent=`${speeds[speedIndex]}×`;localStorage.setItem('tb-speed',String(speeds[speedIndex]));if(playing&&!paused)speakCurrent();});
  langBtn?.addEventListener('click',()=>{if(queue.length){lang=lang==='zh'?'en':'zh';localStorage.setItem('tb-lang',lang);speakCurrent();}});
  document.querySelectorAll('[data-play-brief]').forEach(btn=>btn.addEventListener('click',()=>playQueue(briefTracks,0,btn.dataset.playBrief)));
  document.querySelectorAll('[data-play-brief-track]').forEach(btn=>btn.addEventListener('click',()=>playQueue(briefTracks,Number(btn.dataset.playBriefTrack),'zh')));
  document.querySelectorAll('[data-play-all]').forEach(btn=>btn.addEventListener('click',()=>playTrack(0,btn.dataset.playAll)));
  document.querySelectorAll('[data-play-track]').forEach(btn=>btn.addEventListener('click',()=>{
    const index=Number(btn.dataset.playTrack),language=btn.dataset.playLang||'zh';
    const end=btn.dataset.playEnd?Number(btn.dataset.playEnd):undefined;
    playTrack(index,language,end);
  }));

  // --- GA4: one event after five accumulated visible seconds ---
  if (window.TRANSBRIEF_GA_ENABLED !== true) return;
  let sent = false;
  let visibleSince = document.visibilityState === 'visible' ? performance.now() : null;
  let visibleMs = 0;
  let timer;
  const accumulated = () => visibleMs + (visibleSince === null ? 0 : performance.now() - visibleSince);
  const maybeSend = () => {
    if (sent || document.visibilityState !== 'visible') return;
    if (typeof window.gtag !== 'function') { timer = setTimeout(maybeSend, 1000); return; }
    if (accumulated() < 5000) { schedule(); return; }
    window.gtag('event', 'stay_5_seconds', { page_path: location.pathname, page_title: document.title });
    sent = true;
  };
  const schedule = () => { clearTimeout(timer); timer = setTimeout(maybeSend, Math.max(0, 5000 - accumulated())); };
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') { visibleSince = performance.now(); schedule(); }
    else if (visibleSince !== null) { visibleMs += performance.now() - visibleSince; visibleSince = null; clearTimeout(timer); }
  });
  schedule();

  // --- GA4: scroll depth, once per page per event ---
  const scrollSent = { scroll_50: false, scroll_bottom: false };
  const checkScroll = () => {
    if (scrollSent.scroll_50 && scrollSent.scroll_bottom) return;
    if (typeof window.gtag !== 'function') return;
    const doc = document.documentElement;
    const total = Math.max(doc.scrollHeight, document.body ? document.body.scrollHeight : 0);
    if (!total) return;
    const pct = ((window.scrollY + window.innerHeight) / total) * 100;
    if (!scrollSent.scroll_50 && pct >= 50) {
      window.gtag('event', 'scroll_50', { page_path: location.pathname, page_title: document.title });
      scrollSent.scroll_50 = true;
    }
    if (!scrollSent.scroll_bottom && pct >= 90) {
      window.gtag('event', 'scroll_bottom', { page_path: location.pathname, page_title: document.title });
      scrollSent.scroll_bottom = true;
    }
    if (scrollSent.scroll_50 && scrollSent.scroll_bottom) {
      window.removeEventListener('scroll', checkScroll);
    }
  };
  window.addEventListener('scroll', checkScroll, { passive: true });
  checkScroll();

  // --- GA4: story open / audio play / social click ---
  const gaEvent = (name, params) => { if (typeof window.gtag === 'function') window.gtag('event', name, params); };
  document.addEventListener('click', (e) => {
    const link = e.target.closest('a[href]');
    if (link) {
      const href = link.getAttribute('href') || '';
      const story = href.match(/^news-(\d+)\.html/);
      if (story) gaEvent('story_open', { story_index: Number(story[1]), story_title: (link.textContent || '').trim().slice(0, 100), page_path: location.pathname });
      const platform = href.includes('youtube.com') ? 'youtube' : href.includes('facebook.com') ? 'facebook' : href.includes('instagram.com') ? 'instagram' : null;
      if (platform) gaEvent('social_click', { platform, page_path: location.pathname });
    }
    const playBtn = e.target.closest('[data-play-all],[data-play-track],[data-play-brief],[data-play-brief-track],#player-toggle');
    if (playBtn) gaEvent('audio_play', { page_path: location.pathname, page_title: document.title });
  });

})();

(() => {
  document.querySelectorAll('[data-expand-more]').forEach((btn)=>{
    btn.addEventListener('click',()=>{
      const box=document.getElementById(btn.dataset.expandMore); if(!box) return;
      const open=box.hidden; box.hidden=!open; btn.setAttribute('aria-expanded',String(open));
      btn.textContent=btn.textContent.replace(open?'展開':'收起',open?'收起':'展開').replace(open?'▾':'▴',open?'▴':'▾');
    });
  });
  const sizes = ['', 'large', 'xlarge'];
  const labels = { '': '字體', large: '字體 大', xlarge: '字體 特大' };
  const btn = document.getElementById('font-toggle');
  const apply = (value) => {
    if (value) document.documentElement.dataset.font = value;
    else delete document.documentElement.dataset.font;
    if (btn) btn.textContent = labels[value] || '字體';
  };
  apply(localStorage.getItem('transbrief-font') || '');
  btn?.addEventListener('click', () => {
    const next = sizes[(sizes.indexOf(document.documentElement.dataset.font || '') + 1) % sizes.length];
    localStorage.setItem('transbrief-font', next);
    apply(next);
  });
  const licenseWraps=[...document.querySelectorAll('.license-wrap')];
  const closeLicense=(el)=>{el.classList.remove('is-open');el.setAttribute('aria-expanded','false');};
  licenseWraps.forEach((el)=>{
    el.addEventListener('click',(e)=>{
      if(e.target.closest('a')) return;
      if(e.target.closest('.license-note')) return;
      const willOpen=!el.classList.contains('is-open');
      licenseWraps.forEach(closeLicense);
      if(willOpen){el.classList.add('is-open');el.setAttribute('aria-expanded','true');}
      else el.blur();
    });
    el.addEventListener('keydown',(e)=>{
      if(e.key==='Enter'||e.key===' '){e.preventDefault();el.querySelector('.license-label')?.click();}
      if(e.key==='Escape'){closeLicense(el);el.blur();}
    });
  });
  document.addEventListener('click',(e)=>{
    if(!e.target.closest('.license-wrap')) licenseWraps.forEach(closeLicense);
  });
  document.querySelectorAll('.share-button').forEach((el) => {
    el.addEventListener('click', async () => {
      const payload = { title: el.dataset.shareTitle || document.title, url: location.href };
      const original = el.textContent;
      if (navigator.share) { try { await navigator.share(payload); return; } catch (e) { if (e && e.name === 'AbortError') return; } }
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(payload.url);
        else { const ta=document.createElement('textarea'); ta.value=payload.url; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); }
        el.textContent = '連結已複製';
      } catch { el.textContent = '複製失敗，請複製網址'; }
      setTimeout(() => { el.textContent = original; }, 2000);
    });
  });
})();
