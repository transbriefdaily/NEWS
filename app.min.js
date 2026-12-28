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
  let lang=localStorage.getItem('tb-lang')||'zh',queue=[],queueOffset=0,pos=-1,playing=false,paused=false,generation=0,chunks=[],chunkPos=0,charInChunk=0;
  const gaEvent=(name,params)=>{if(window.TRANSBRIEF_GA_ENABLED===true&&typeof window.gtag==='function')window.gtag('event',name,params);};
  const textOf=(item)=>lang==='zh'?item.zhText:item.enText;
  const splitChunks=(text)=>{const parts=String(text||'').match(/[^。！？.!?]+[。！？.!?]*/g)||[String(text||'')];const out=[];let buf='';for(const part of parts){if((buf+part).length>180&&buf){out.push(buf);buf=part;}else buf+=part;}if(buf)out.push(buf);return out.length?out:[''];};
  const queueChars=()=>queue.reduce((n,item)=>n+textOf(item).length,0);
  const spokenChars=()=>{let n=0;for(let i=0;i<pos;i++)n+=textOf(queue[i]).length;for(let i=0;i<chunkPos;i++)n+=(chunks[i]||'').length;return n+charInChunk;};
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
    metaEl.textContent=`${item.region||''} · ${queueOffset+pos+1}/${queueOffset+queue.length}`;
    if(toggleBtn)toggleBtn.textContent=paused?'▶':'⏸';
    if(langBtn)langBtn.textContent=lang==='zh'?'EN':'中文';
    if(jumpSel&&jumpSel.dataset.queueKey!==`${queueOffset}:${queue.length}`){jumpSel.dataset.queueKey=`${queueOffset}:${queue.length}`;jumpSel.innerHTML='';queue.forEach((t,i)=>{const o=document.createElement('option');o.value=String(queueOffset+i);o.textContent=`跳到第${queueOffset+i+1}則`;jumpSel.appendChild(o);});}
    if(jumpSel)jumpSel.value=String(queueOffset+pos);
    document.querySelectorAll('[data-play-track]').forEach(b=>{const on=Number(b.dataset.playTrack)===queueOffset+pos&&playing&&!paused;b.textContent=(on?'⏸ ':'▶ ')+(b.dataset.playLang==='en'?'English':'中文');});
    if(progressEl){const total=queueChars();progressEl.value=String(total?Math.min(100,(spokenChars()/total)*100):0);}
  }
  function speakCurrent(fromChunk){
    const item=queue[pos];if(!item){playing=false;paused=false;if(toggleBtn)toggleBtn.textContent='▶';if(metaEl)metaEl.textContent='本版播放完成';if(progressEl)progressEl.value='100';return;}
    if(!('speechSynthesis' in window)){if(metaEl)metaEl.textContent='此瀏覽器不支援語音播放';return;}
    const gen=++generation;window.speechSynthesis.cancel();
    chunks=splitChunks(textOf(item));chunkPos=Math.max(0,Math.min(fromChunk||0,chunks.length-1));charInChunk=0;
    playing=true;paused=false;show(item);
    const speakChunk=()=>{
      if(gen!==generation||paused)return;
      if(chunkPos>=chunks.length){pos+=1;speakCurrent();return;}
      const utter=new SpeechSynthesisUtterance(chunks[chunkPos]);
      utter.lang=lang==='zh'?'zh-TW':'en-US';
      utter.rate=speeds[speedIndex]*(lang==='en'?EN_RATE_FACTOR:1);
      const voice=voiceFor(lang);if(voice)utter.voice=voice;
      utter.onboundary=(e)=>{if(gen!==generation)return;charInChunk=e.charIndex||0;show(item);};
      utter.onend=()=>{if(gen!==generation||paused)return;chunkPos+=1;charInChunk=0;show(item);speakChunk();};
      utter.onerror=(e)=>{if(gen!==generation||paused||e.error==='canceled'||e.error==='interrupted')return;chunkPos+=1;charInChunk=0;speakChunk();};
      window.speechSynthesis.speak(utter);
    };
    speakChunk();
  }
  function playQueue(items,start,language){
    if(!items.length)return;lang=language||lang;localStorage.setItem('tb-lang',lang);
    queue=items;queueOffset=items===tracks?0:(tracks.indexOf(items[0])>=0?tracks.indexOf(items[0]):0);pos=Math.max(0,Math.min(start,items.length-1));
    gaEvent('audio_play',{page_path:location.pathname,page_title:document.title,lang});
    speakCurrent();
  }
  // Real progress: bar reflects characters actually spoken; dragging
  // seeks to the nearest sentence chunk in the queue.
  progressEl?.addEventListener('input',()=>{
    if(!queue.length)return;
    const total=queueChars();if(!total)return;
    let target=(Number(progressEl.value)/100)*total;
    for(let i=0;i<queue.length;i++){
      const len=textOf(queue[i]).length;
      if(target<=len){pos=i;const cs=splitChunks(textOf(queue[i]));let acc=0,idx=0;
        while(idx<cs.length-1&&acc+cs[idx].length<target){acc+=cs[idx].length;idx++;}
        gaEvent('audio_play',{page_path:location.pathname,page_title:document.title,lang,seek:true});
        speakCurrent(idx);return;}
      target-=len;
    }
    pos=queue.length-1;speakCurrent();
  });
  const playTrack=(index,language,end)=>playQueue(tracks.slice(index,end??tracks.length),0,language);
  toggleBtn?.addEventListener('click',()=>{
    if(!queue.length){playTrack(0,lang);return;}
    if(!('speechSynthesis' in window))return;
    if(paused){paused=false;window.speechSynthesis.resume();gaEvent('audio_play',{page_path:location.pathname,page_title:document.title,lang,resume:true});show(queue[pos]);}
    else if(playing){paused=true;window.speechSynthesis.pause();show(queue[pos]);}
    else speakCurrent();
  });
  if(jumpSel){jumpSel.addEventListener('change',()=>playTrack(Number(jumpSel.value),lang));}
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
  document.addEventListener('click', (e) => {
    const link = e.target.closest('a[href]');
    if (link) {
      const href = link.getAttribute('href') || '';
      const story = href.match(/^news-(\d+)\.html/);
      if (story) gaEvent('story_open', { story_index: Number(story[1]), story_title: (link.textContent || '').trim().slice(0, 100), page_path: location.pathname });
      const platform = href.includes('youtube.com') ? 'youtube' : href.includes('facebook.com') ? 'facebook' : href.includes('instagram.com') ? 'instagram' : href.includes('substack.com') ? 'substack' : href.includes('portaly.cc') ? 'portaly' : null;
      if (platform) gaEvent('social_click', { platform, page_path: location.pathname });
    }
    // audio_play is emitted by playQueue/resume/seek only, so pausing
    // or toggling no longer inflates play counts.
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
      const feedback = (msg) => { el.textContent = msg; setTimeout(() => { el.textContent = original; }, 2500); };
      // 系統分享的無聲失敗對策（2026-12-28 實機點測：民生指南三頁分享鈕皆
      // 「按了沒反應」）：有些 App 內嵌瀏覽器（WebView）的 navigator.share
      // 會在分享面板根本沒出現時立刻以 AbortError 拒絕，或永遠不回應，
      // 舊寫法兩種情況都靜默返回。改為：canShare 先驗；300ms 內 AbortError
      // 視為面板沒出現、1500ms 未回應視為掛住，皆改走複製＋文字回饋；
      // 超過 300ms 的 AbortError 才是使用者真的取消面板，維持靜默。
      let canShare = false;
      if (navigator.share) {
        try { canShare = !navigator.canShare || navigator.canShare(payload); }
        catch { canShare = false; }
      }
      if (canShare) {
        const started = Date.now();
        const sharePromise = navigator.share(payload);
        sharePromise.catch(() => {});
        try {
          await Promise.race([
            sharePromise,
            new Promise((_, reject) => setTimeout(() => reject(new Error('share-timeout')), 1500)),
          ]);
          return;
        } catch (e) {
          if (e && e.name === 'AbortError' && Date.now() - started > 300) return;
        }
      }
      // 複製備援鏈（2026-12-28 復驗後補完）：Clipboard API「存在但被拒絕」
      // 時不可直接宣告失敗——本站 App 內瀏覽器實測 writeText 被拒，但點擊
      // 手勢內的同步 execCommand('copy') 是另一條路。鏈條：writeText 成功
      // →已複製；被拒→傳統 textarea 法；兩者皆敗→才顯示失敗訊息。
      const legacyCopy = () => {
        const ta = document.createElement('textarea');
        ta.value = payload.url;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        try { ta.setSelectionRange(0, ta.value.length); } catch {}
        let ok = false;
        try { ok = document.execCommand('copy'); } catch { ok = false; }
        ta.remove();
        return ok;
      };
      let copied = false;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        try { await navigator.clipboard.writeText(payload.url); copied = true; }
        catch { copied = legacyCopy(); }
      } else {
        copied = legacyCopy();
      }
      feedback(copied ? '連結已複製' : '複製失敗，請複製網址');
    });
  });
})();
