(() => {
  'use strict';
  const root = document.documentElement;
  const cards = [...document.querySelectorAll('.news-card')];
  cards.forEach((card) => {
    const pending = card.querySelector('.pending');
    if (pending) card.setAttribute('aria-label', '此新聞來源待人工核對');
  });
  // Keep external navigation explicit and safe.
  document.querySelectorAll('a[href]').forEach((link) => {
    try {
      const url = new URL(link.href, location.href);
      if (url.protocol !== 'https:' && url.origin !== location.origin && url.protocol !== 'http:') link.removeAttribute('href');
    } catch (_) { link.removeAttribute('href'); }
  });
  // Add a compact reading-progress indicator without affecting layout.
  const bar = document.createElement('div');
  bar.setAttribute('aria-hidden', 'true');
  bar.style.cssText = 'position:fixed;inset:0 0 auto 0;height:3px;z-index:20;background:linear-gradient(90deg,#ef5661,#ffbd2e);transform-origin:left;transform:scaleX(0);pointer-events:none';
  document.body.appendChild(bar);
  let progressFrame = 0;
  const updateProgress = () => {
    progressFrame = 0;
    const max = document.documentElement.scrollHeight - window.innerHeight;
    bar.style.transform = `scaleX(${max > 0 ? window.scrollY / max : 0})`;
  };
  const scheduleProgress = () => {
    if (!progressFrame) progressFrame = requestAnimationFrame(updateProgress);
  };
  addEventListener('scroll', scheduleProgress, {passive:true});
  addEventListener('resize', scheduleProgress, {passive:true});
  scheduleProgress();

  // Use the browser's built-in speech synthesis for the bilingual narration desk.
  const speechButtons = [...document.querySelectorAll('[data-speak-target]')];
  const speechStatus = document.querySelector('#speech-status');
  let speechChunks = [];
  let speechIndex = 0;
  let activeLanguage = 'zh-TW';
  let speechTarget = null;
  let highlightTimer = null;
  let activeAudio = null;
  const replayCounts = new Map();
  const speechSupported = 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window;
  const getPreferredVoice = (language) => {
    const voices = window.speechSynthesis.getVoices();
    const normalized = language.toLowerCase();
    const preferred = normalized.startsWith('zh')
      ? [
          'Microsoft HsiaoChen Online (Natural) - Chinese (Taiwan)',
          'Microsoft YunJhe Online (Natural) - Chinese (Taiwan)',
          'Microsoft HsiaoChen - Chinese (Taiwan)',
          'Microsoft YunJhe - Chinese (Taiwan)',
        ]
      : [
          'Microsoft Aria Online (Natural) - English (United States)',
          'Microsoft Jenny Online (Natural) - English (United States)',
          'Microsoft Guy Online (Natural) - English (United States)',
          'Microsoft Zira Desktop - English (United States)',
        ];
    return preferred.map((name) => voices.find((voice) => voice.name === name)).find(Boolean)
      || voices.find((voice) => voice.lang.toLowerCase() === normalized)
      || voices.find((voice) => voice.lang.toLowerCase().startsWith(normalized.split('-')[0]));
  };
  if (speechSupported) window.speechSynthesis.getVoices();
  const setSpeechStatus = (message) => {
    if (speechStatus) speechStatus.textContent = message;
  };
  const clearSpeechHighlight = () => {
    speechTarget?.querySelectorAll('.speech-char.is-spoken').forEach((node) => node.classList.remove('is-spoken'));
  };
  const markSpeechHighlight = (endOffset) => {
    if (!speechTarget) return;
    let offset = 0;
    speechTarget.querySelectorAll('.speech-char').forEach((node) => {
      const length = (node.textContent || '').length;
      node.classList.toggle('is-spoken', offset + length <= endOffset);
      offset += length;
    });
  };
  const stopHighlightTimer = () => {
    if (highlightTimer !== null) window.clearInterval(highlightTimer);
    highlightTimer = null;
  };
  const startFallbackHighlight = (chunk) => {
    stopHighlightTimer();
    const startedAt = performance.now();
    const duration = Math.max(1200, chunk.text.length * (activeLanguage === 'zh-TW' ? 85 : 65));
    const update = () => {
      const ratio = Math.min(1, (performance.now() - startedAt) / duration);
      markSpeechHighlight(chunk.start + Math.floor(chunk.text.length * ratio));
      if (ratio >= 1) stopHighlightTimer();
    };
    update();
    highlightTimer = window.setInterval(update, 80);
  };
  const finishSpeech = () => {
    stopHighlightTimer();
    markSpeechHighlight(Number.MAX_SAFE_INTEGER);
    speechChunks = [];
    speechIndex = 0;
    setSpeechStatus('旁白播放完成');
  };
  const speakNextChunk = () => {
    if (speechIndex >= speechChunks.length) {
      finishSpeech();
      return;
    }
    const chunk = speechChunks[speechIndex];
    const utterance = new SpeechSynthesisUtterance(chunk.text);
    utterance.lang = activeLanguage;
    utterance.voice = getPreferredVoice(activeLanguage) || null;
    utterance.rate = activeLanguage === 'zh-TW' ? 0.9 : 0.88;
    utterance.pitch = activeLanguage === 'zh-TW' ? 1.02 : 1.0;
    utterance.onstart = () => {
      markSpeechHighlight(chunk.start);
      startFallbackHighlight(chunk);
    };
    utterance.onboundary = (event) => markSpeechHighlight(chunk.start + (event.charIndex || 0));
    utterance.onend = () => {
      stopHighlightTimer();
      markSpeechHighlight(chunk.start + chunk.text.length);
      speechIndex += 1;
      speakNextChunk();
    };
    utterance.onerror = () => {
      stopHighlightTimer();
      speechChunks = [];
      speechIndex = 0;
      setSpeechStatus('瀏覽器無法播放這段旁白');
    };
    setSpeechStatus(`正在播放 ${activeLanguage === 'zh-TW' ? '中文' : 'English'} 旁白（${speechIndex + 1}/${speechChunks.length}）`);
    startFallbackHighlight(chunk);
    window.speechSynthesis.speak(utterance);
  };
  const startSpeech = (button) => {
    const target = document.getElementById(button.dataset.speakTarget);
    if (!target) return;
    const impactCard = target.closest('.impact-card');
    if (impactCard) {
      const replayNote = impactCard.querySelector('[data-replay-note]');
      const targetKey = button.dataset.speakTarget;
      const playCount = (replayCounts.get(targetKey) || 0) + 1;
      replayCounts.set(targetKey, playCount);
      if (replayNote && playCount > 1) {
        replayNote.hidden = false;
        replayNote.textContent = `此項目已重複播放第 ${playCount} 次`;
      }
    }
    if (speechSupported) window.speechSynthesis.cancel();
    if (activeAudio) {
      activeAudio.pause();
      activeAudio.currentTime = 0;
      activeAudio = null;
    }
    activeLanguage = button.dataset.speakLang || 'zh-TW';
    speechTarget = target;
    clearSpeechHighlight();

    // Prefer the free, pre-generated Edge TTS MP3 on each news page.
    const pageMatch = location.pathname.match(/news-(\d+)\.html$/);
    if (pageMatch) {
      const languageKey = activeLanguage.toLowerCase().startsWith('zh') ? 'zh' : 'en';
      const audio = new Audio(`assets/audio/news-${pageMatch[1]}-${languageKey}.mp3`);
      activeAudio = audio;
      audio.preload = 'auto';
      audio.onplay = () => setSpeechStatus(`正在播放 ${languageKey === 'zh' ? '中文' : 'English'} 自然旁白`);
      audio.onended = () => { activeAudio = null; setSpeechStatus('旁白播放完成'); };
      audio.onerror = () => {
        activeAudio = null;
        setSpeechStatus('音檔尚未產生，改用瀏覽器朗讀');
        if (!speechSupported) return;
        speakBrowserSpeech(target);
      };
      audio.play().catch(() => audio.onerror?.());
      return;
    }

    if (!speechSupported) {
      setSpeechStatus('此頁尚未提供音檔，且瀏覽器不支援內建朗讀');
      return;
    }
    speakBrowserSpeech(target);
  };
  const speakBrowserSpeech = (target) => {
    const text = target.textContent || '';
    speechChunks = [];
    const sentencePattern = /[^。！？.!?]+[。！？.!?]?/g;
    let match;
    while ((match = sentencePattern.exec(text)) !== null) {
      speechChunks.push({ text: match[0], start: match.index });
    }
    if (!speechChunks.length) speechChunks = [{ text, start: 0 }];
    speechIndex = 0;
    speakNextChunk();
  };
  speechButtons.forEach((button) => button.addEventListener('click', () => startSpeech(button)));
  document.querySelector('[data-speech-stop]')?.addEventListener('click', () => {
    if (!speechSupported) return;
    if (speechSupported) window.speechSynthesis.cancel();
    if (activeAudio) {
      activeAudio.pause();
      activeAudio.currentTime = 0;
      activeAudio = null;
    }
    stopHighlightTimer();
    speechChunks = [];
    speechIndex = 0;
    clearSpeechHighlight();
    setSpeechStatus('旁白已停止');
  });
  if (!speechSupported && !location.pathname.match(/news-\d+\.html$/)) {
    speechButtons.forEach((button) => { button.disabled = true; });
    setSpeechStatus('此瀏覽器不支援內建朗讀，請使用新聞頁的音檔旁白');
  }

  // Send one privacy-conscious GA4 event after five accumulated visible seconds.
  if (window.TRANSBRIEF_GA_ENABLED !== true) return;
  let fiveSecondEventSent = false;
  let visibleStartedAt = document.visibilityState === 'visible' ? performance.now() : null;
  let visibleMilliseconds = 0;
  let fiveSecondTimer;
  let gtagRetryCount = 0;
  const maxGtagRetries = 10;
  const retryDelay = 1000;
  const accumulatedVisibleTime = () => (
    visibleMilliseconds + (visibleStartedAt === null ? 0 : performance.now() - visibleStartedAt)
  );
  const sendFiveSecondEvent = () => {
    if (fiveSecondEventSent || document.visibilityState !== 'visible') return;
    if (typeof window.gtag !== 'function') {
      if (gtagRetryCount < maxGtagRetries) {
        gtagRetryCount += 1;
        fiveSecondTimer = window.setTimeout(sendFiveSecondEvent, retryDelay);
      }
      return;
    }
    if (accumulatedVisibleTime() < 5000) {
      scheduleFiveSecondEvent();
      return;
    }
    window.gtag('event', 'stay_5_seconds', {
      page_path: location.pathname,
      page_title: document.title
    });
    fiveSecondEventSent = true;
  };
  const scheduleFiveSecondEvent = () => {
    window.clearTimeout(fiveSecondTimer);
    const remaining = Math.max(0, 5000 - accumulatedVisibleTime());
    fiveSecondTimer = window.setTimeout(sendFiveSecondEvent, remaining);
  };
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      visibleStartedAt = performance.now();
      scheduleFiveSecondEvent();
    } else if (visibleStartedAt !== null) {
      visibleMilliseconds += performance.now() - visibleStartedAt;
      visibleStartedAt = null;
      window.clearTimeout(fiveSecondTimer);
    }
  });
  scheduleFiveSecondEvent();
})();
