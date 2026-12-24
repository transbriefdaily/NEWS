(() => {
  'use strict';

  // --- Playlist player: play the whole edition continuously ---
  const playlistEl = document.getElementById('playlist-data');
  const player = document.getElementById('player');
  let tracks = [];
  try { tracks = JSON.parse(playlistEl?.textContent || '[]'); } catch (_) { tracks = []; }

  const audio = new Audio();
  audio.preload = 'auto';
  let current = -1;
  let lang = localStorage.getItem('tb-lang') || 'zh';
  const speeds = [1, 1.15, 1.3, 0.9];
  const EN_RATE_FACTOR = 0.85; // 英文語音預設慢一點（使用者 2026-12-25 要求），速度切換仍可用
  let speedIndex = Math.max(0, speeds.indexOf(Number(localStorage.getItem('tb-speed')) || 1));

  const toggleBtn = document.getElementById('player-toggle');
  const titleEl = document.getElementById('player-title');
  const metaEl = document.getElementById('player-meta');
  const progressEl = document.getElementById('player-progress');
  const speedBtn = document.getElementById('player-speed');
  const langBtn = document.getElementById('player-lang');

  if (speedBtn) speedBtn.textContent = `${speeds[speedIndex]}×`;
  const fmt = (s) => {
    if (!Number.isFinite(s)) return '0:00';
    const m = Math.floor(s / 60);
    const sec = Math.floor(s % 60).toString().padStart(2, '0');
    return `${m}:${sec}`;
  };

  const updateMeta = () => {
    if (current < 0 || !tracks[current]) return;
    const track = tracks[current];
    titleEl.textContent = lang === 'zh' ? track.title : track.titleEn;
    metaEl.textContent = `${track.region} · ${current + 1}/${tracks.length} · ${fmt(audio.currentTime)} / ${fmt(audio.duration)}`;
    document.querySelectorAll('[data-play-track]').forEach((btn) => {
      const active = Number(btn.dataset.playTrack) === current && !audio.paused;
      btn.textContent = active ? '⏸' : (btn.classList.contains('row-play') ? '▶' : btn.textContent.replace('⏸', '▶'));
    });
  };

  const playTrack = (index, language) => {
    if (!tracks.length) return;
    lang = language || lang;
    current = Math.max(0, Math.min(index, tracks.length - 1));
    if (tracks[current].zhText && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel(); audio.pause();
      const utter=new SpeechSynthesisUtterance(lang==='zh'?tracks[current].zhText:tracks[current].enText);
      utter.lang=lang==='zh'?'zh-TW':'en-US'; utter.rate=speeds[speedIndex]*(lang==='en'?EN_RATE_FACTOR:1);
      const voice=window.speechSynthesis.getVoices().find(v=>v.lang&&v.lang.toLowerCase().startsWith(lang));
      if(voice) utter.voice=voice;
      utter.onend=()=>{ if(current<tracks.length-1) playTrack(current+1,lang); else {toggleBtn.textContent='▶'; metaEl.textContent='本版播放完成';} };
      player.hidden=false; document.body.classList.add('has-player'); toggleBtn.textContent='⏸';
      langBtn.textContent=lang==='zh'?'EN':'中文'; localStorage.setItem('tb-lang',lang);
      const jump=document.getElementById('player-jump'); if(jump) jump.value=String(current);
      window.speechSynthesis.speak(utter); updateMeta(); return;
    }
    audio.src = tracks[current][lang];
    audio.playbackRate = speeds[speedIndex];
    player.hidden = false;
    document.body.classList.add('has-player');
    langBtn.textContent = lang === 'zh' ? 'EN' : '中文';
    localStorage.setItem('tb-lang', lang);
    if ('mediaSession' in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: lang === 'zh' ? tracks[current].title : tracks[current].titleEn,
        artist: '譯界簡報 TransBrief',
        album: tracks[current].region,
      });
      navigator.mediaSession.setActionHandler('play', () => audio.play());
      navigator.mediaSession.setActionHandler('pause', () => audio.pause());
      navigator.mediaSession.setActionHandler('previoustrack', () => playTrack(current - 1, lang));
      navigator.mediaSession.setActionHandler('nexttrack', () => playTrack(current + 1, lang));
    }
    audio.load();
    const tryPlay = () => audio.play().catch(() => {
      setTimeout(() => audio.play().catch(() => {
        metaEl.textContent = '播放被瀏覽器擋下，請再按一次播放';
      }), 300);
    });
    tryPlay();
    updateMeta();
  };

  toggleBtn?.addEventListener('click', () => {
    if (current < 0) { playTrack(0, lang); return; }
    if ('speechSynthesis' in window && (window.speechSynthesis.speaking || window.speechSynthesis.paused)) {
      if (window.speechSynthesis.paused) { window.speechSynthesis.resume(); toggleBtn.textContent='⏸'; }
      else { window.speechSynthesis.pause(); toggleBtn.textContent='▶'; } return;
    }
    if (audio.paused) audio.play().catch(() => {}); else audio.pause();
  });
  const jumpSel=document.getElementById('player-jump');
  if(jumpSel){ tracks.forEach((t,i)=>{const o=document.createElement('option');o.value=String(i);o.textContent=`跳到第${i+1}則`;jumpSel.appendChild(o);});
    jumpSel.addEventListener('change',()=>playTrack(Number(jumpSel.value),lang)); }
  document.getElementById('player-prev')?.addEventListener('click', () => playTrack(current - 1, lang));
  document.getElementById('player-next')?.addEventListener('click', () => playTrack(current + 1, lang));
  speedBtn?.addEventListener('click', () => {
    speedIndex = (speedIndex + 1) % speeds.length;
    audio.playbackRate = speeds[speedIndex];
    speedBtn.textContent = `${speeds[speedIndex]}×`;
    localStorage.setItem('tb-speed', String(speeds[speedIndex]));
  });
  langBtn?.addEventListener('click', () => {
    if (current < 0) return;
    const at = audio.currentTime;
    playTrack(current, lang === 'zh' ? 'en' : 'zh');
    audio.addEventListener('loadedmetadata', () => { audio.currentTime = Math.min(at, audio.duration || at); }, { once: true });
  });
  progressEl?.addEventListener('input', () => {
    if (Number.isFinite(audio.duration)) audio.currentTime = (progressEl.value / 100) * audio.duration;
  });

  audio.addEventListener('play', () => { toggleBtn.textContent = '⏸'; updateMeta(); });
  audio.addEventListener('pause', () => { toggleBtn.textContent = '▶'; updateMeta(); });
  const paras = [...document.querySelectorAll('.narrate-para')];
  const pageTrackBtn = document.querySelector('[data-play-track]');
  const highlightPara = () => {
    if (!paras.length || !pageTrackBtn) return;
    const onThisPage = Number(pageTrackBtn.dataset.playTrack) === current && !audio.paused
      && pageTrackBtn.dataset.playLang === lang;
    if (!onThisPage || !Number.isFinite(audio.duration) || !audio.duration) {
      paras.forEach((el) => el.classList.remove('reading'));
      return;
    }
    const total = paras.reduce((sum, el) => sum + el.textContent.length, 0) || 1;
    let target = (audio.currentTime / audio.duration) * total;
    let active = paras[paras.length - 1];
    for (const el of paras) {
      target -= el.textContent.length;
      if (target <= 0) { active = el; break; }
    }
    paras.forEach((el) => el.classList.toggle('reading', el === active));
  };
  audio.addEventListener('timeupdate', () => {
    highlightPara();
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      progressEl.value = String((audio.currentTime / audio.duration) * 100);
    }
    updateMeta();
  });
  audio.addEventListener('ended', () => {
    if (current < tracks.length - 1) playTrack(current + 1, lang);
    else { toggleBtn.textContent = '▶'; metaEl.textContent = '本版播放完成'; }
  });
  audio.addEventListener('error', () => {
    if (current >= 0) metaEl.textContent = '這則音檔尚未產生，已跳到下一則';
    if (current < tracks.length - 1) setTimeout(() => playTrack(current + 1, lang), 600);
  });

  // --- Homepage brief: speak only title + summary of lead stories ---
  const briefEl = document.getElementById('brief-data');
  let briefTracks = [];
  try { briefTracks = JSON.parse(briefEl?.textContent || '[]'); } catch (_) { briefTracks = []; }
  let briefSpeaking = false;
  const speakBrief = (start, language) => {
    if (!briefTracks.length || !('speechSynthesis' in window)) return;
    window.speechSynthesis.cancel();
    audio.pause();
    briefSpeaking = true;
    player.hidden = false;
    document.body.classList.add('has-player');
    let i = start;
    const next = () => {
      if (!briefSpeaking) return;
      if (i >= briefTracks.length) {
        briefSpeaking = false;
        toggleBtn.textContent = '▶';
        metaEl.textContent = '本版播放完成';
        return;
      }
      const track = tracks[i];
      titleEl.textContent = track ? (language === 'zh' ? track.title : track.titleEn) : '';
      metaEl.textContent = `${i + 1}/${briefTracks.length}`;
      toggleBtn.textContent = '⏸';
      const utter = new SpeechSynthesisUtterance(briefTracks[i][language]);
      utter.lang = language === 'zh' ? 'zh-TW' : 'en-US';
      utter.rate = speeds[speedIndex] * (language === 'en' ? EN_RATE_FACTOR : 1);
      const voice = window.speechSynthesis.getVoices().find((v) => v.lang && v.lang.toLowerCase().startsWith(language === 'zh' ? 'zh' : 'en'));
      if (voice) utter.voice = voice;
      utter.onend = () => { i += 1; next(); };
      utter.onerror = () => { i += 1; next(); };
      window.speechSynthesis.speak(utter);
    };
    next();
  };
  document.querySelectorAll('[data-play-brief]').forEach((btn) => {
    btn.addEventListener('click', () => speakBrief(0, btn.dataset.playBrief));
  });
  document.querySelectorAll('[data-play-brief-track]').forEach((btn) => {
    btn.addEventListener('click', () => speakBrief(Number(btn.dataset.playBriefTrack), 'zh'));
  });
  toggleBtn?.addEventListener('click', () => {
    if (briefSpeaking) {
      if (window.speechSynthesis.paused) { window.speechSynthesis.resume(); toggleBtn.textContent = '⏸'; }
      else { window.speechSynthesis.pause(); toggleBtn.textContent = '▶'; }
    }
  });

  document.querySelectorAll('[data-play-all]').forEach((btn) => {
    btn.addEventListener('click', () => playTrack(0, btn.dataset.playAll));
  });
  document.querySelectorAll('[data-play-track]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const index = Number(btn.dataset.playTrack);
      const language = btn.dataset.playLang || 'zh';
      if (index === current && language === lang && !audio.paused) audio.pause();
      else if (index === current && language === lang && audio.paused && audio.src) audio.play().catch(() => {});
      else playTrack(index, language);
    });
  });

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
