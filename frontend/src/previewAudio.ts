/** Injected into the preview iframe after each card document is rendered. */
const previewContentSecurityPolicy = [
  "default-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "navigate-to 'none'",
  "object-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline' data:",
  "img-src http://127.0.0.1:8765 data: blob:",
  "media-src http://127.0.0.1:8765 data: blob:",
  "font-src http://127.0.0.1:8765 data:",
  "connect-src http://127.0.0.1:8765",
].join('; ')

export function buildPreviewAudioScript(): string {
  // This script lives for the whole iframe session. An AbortController owns
  // both the current fetch/playback and the rest of its autoplay queue.
  return `<script>(()=>{
    const qa = document.getElementById("qa");
    let current = null;

    const mark = (button, playing) => {
      button.classList.toggle("playing", playing);
      button.setAttribute("aria-pressed", String(playing));
    };
    const stop = () => {
      if (current) current.controller.abort();
      current = null;
    };
    const play = async (button, signal) => {
      let blobUrl;
      try {
        const response = await fetch(button.dataset.audio, {cache: "no-store", signal});
        if (signal.aborted || !response.ok) return;
        const blob = await response.blob();
        if (signal.aborted || !qa.contains(button)) return;
        blobUrl = URL.createObjectURL(blob);
        const audio = new Audio(blobUrl);
        await new Promise((resolve) => {
          let finished = false;
          const finish = () => {
            if (finished) return;
            finished = true;
            signal.removeEventListener("abort", finish);
            audio.onended = audio.onerror = null;
            if (!audio.paused) audio.pause();
            mark(button, false);
            resolve();
          };
          signal.addEventListener("abort", finish, {once: true});
          audio.onended = audio.onerror = finish;
          try {
            audio.play().then(() => { if (!finished) mark(button, true); }, finish);
          } catch { finish(); }
        });
      } catch {
        // Missing assets and blocked autoplay must not disable later replays.
      } finally {
        if (blobUrl) URL.revokeObjectURL(blobUrl);
      }
    };
    const start = async (buttons) => {
      stop();
      const queue = { controller: new AbortController(), button: null };
      current = queue;
      for (const button of buttons) {
        if (current !== queue) break;
        if (!button.dataset.audio || !qa.contains(button)) continue;
        queue.button = button;
        await play(button, queue.controller.signal);
      }
      if (current === queue) current = null;
    };
    const autoplay = () => {
      const buttons = qa.querySelectorAll(".anki-audio[data-audio]");
      // FrontSide buttons stay clickable on the answer without replaying it.
      void start(Array.from(buttons).filter(button => button.dataset.autoplay !== "false"));
    };
    qa.addEventListener("click", event => {
      const button = event.target.closest?.(".anki-audio[data-audio]");
      if (!button || button.disabled) return;
      if (current?.button === button) stop();
      else void start([button]);
    });
    qa.addEventListener("ankihelper:before-content", stop);
    qa.addEventListener("ankihelper:after-content", autoplay);
    window.addEventListener("pagehide", stop);
    autoplay();
  })()</script>`
}

export type PreviewPlatform = 'desktop' | 'ankidroid'

export const PREVIEW_SCREEN: Record<PreviewPlatform, { width: number; height: number }> = {
  desktop: { width: 1280, height: 720 },
  ankidroid: { width: 360, height: 800 },
}

export type PreviewDocumentOptions = {
  templateIndex?: number
  platform?: PreviewPlatform
  nightMode?: boolean
}

/** css_browser_selector classes Anki's webview puts on <html>. */
const DOCUMENT_CLASSES: Record<PreviewPlatform, string[]> = {
  desktop: ['js', 'webkit', 'chrome', 'win'],
  ankidroid: ['js', 'webkit', 'chrome', 'mobile', 'android', 'linux'],
}

/** What Anki's body_classes_for_card_ord() adds next to `card cardN`. */
const BODY_CLASSES: Record<PreviewPlatform, string[]> = {
  desktop: ['isWin'],
  ankidroid: [],
}

const NIGHT_CLASSES: Record<PreviewPlatform, string[]> = {
  desktop: ['nightMode', 'night_mode'],
  ankidroid: ['night_mode', 'nightMode', 'ankidroid_dark_mode'],
}

/** Anki desktop defines this before card scripts run; AnkiDroid leaves it unset. */
const ANKI_PLATFORM: Record<PreviewPlatform, string | null> = {
  desktop: 'desktop',
  ankidroid: null,
}

/** Anki's reviewer.scss, which cascades before the note type styling. */
const REVIEWER_CSS = [
  'html{height:100%;background:#fff}',
  'html.nightMode{background:#2f2f31}',
  'html.ankidroid_dark_mode{background:#303030}',
  'body{margin:20px;min-height:calc(100% - 40px);box-sizing:border-box;overflow-wrap:break-word;',
  'background-size:cover;background-repeat:no-repeat;background-position:top;background-attachment:fixed}',
  'body.nightMode{background-color:#2f2f31;color:#f5f5f5}',
  'body.ankidroid_dark_mode{background-color:#303030}',
  'hr{background-color:#a0a0a0;margin:1em 0;border:none;height:1px}',
  'img{max-width:100%;max-height:95vh}',
  'li{text-align:start}',
  'pre{text-align:left}',
  'button{margin:1em 0.5em}',
  '#typeans{width:100%;box-sizing:border-box;line-height:1.75}',
  'code#typeans{white-space:pre-wrap;font-variant-ligatures:none}',
  '.typeGood{background:#afa;color:black}',
  '.typeBad{color:black;background:#faa}',
  '.typeMissed{color:black;background:#ccc}',
  '.nightMode .latex{filter:invert(100%)}',
  '.drawing{zoom:50%}',
  '.nightMode img.drawing{filter:invert(1) hue-rotate(180deg)}',
].join('')

export type PreviewAppearanceMessage = { type: 'ankihelper:appearance'; platform: PreviewPlatform; nightMode: boolean }
export type PreviewContentMessage = { type: 'ankihelper:content'; html: string; templateIndex: number }
export type PreviewLiveMessage = PreviewAppearanceMessage | PreviewContentMessage

/**
 * Listens for live updates from the parent window so switching PC/AnkiDroid,
 * night mode, or the front/back/note/cloze side can restyle or re-render the
 * already-loaded document instead of forcing a full iframe reload.
 *
 * A full reload matters for more than the blank-white flash and interrupted
 * audio: this document runs inside a sandboxed `srcdoc` iframe with no
 * `allow-same-origin`, so every fresh `srcdoc` load gets its own unique,
 * throwaway origin. A card template that saves state to `sessionStorage` or
 * `localStorage` to stay consistent across a front/back flip (e.g. a randomly
 * picked mascot that should look the same on both sides of one card) can
 * never see that state again once the iframe reloads - it always looks like
 * a brand-new browsing context. Pushing new "qa" content into the *same*,
 * never-reloaded document keeps that storage intact, matching how Anki's own
 * webview flips a card in place rather than navigating to a new page.
 * Subsequent cards refresh the media lookup table in place and keep the
 * first document's storage, event handlers and media observer.
 */
function buildLiveUpdateScript(): string {
  const documentJson = JSON.stringify(DOCUMENT_CLASSES)
  const bodyJson = JSON.stringify(BODY_CLASSES)
  const nightJson = JSON.stringify(NIGHT_CLASSES)
  const platformJson = JSON.stringify(ANKI_PLATFORM)
  const screenJson = JSON.stringify(PREVIEW_SCREEN)
  return `<script>(()=>{
    const DOC = ${documentJson};
    const BODY = ${bodyJson};
    const NIGHT = ${nightJson};
    const PLATFORM = ${platformJson};
    const SCREEN = ${screenJson};
    const union = map => [...new Set(Object.values(map).flat())];
    const allDoc = union(DOC);
    const allBody = union(BODY);
    const allNight = union(NIGHT);
    const applyAppearance = (platform, nightMode) => {
      const doc = DOC[platform] || DOC.desktop;
      const body = BODY[platform] || BODY.desktop;
      const night = nightMode ? (NIGHT[platform] || NIGHT.desktop) : [];
      const html = document.documentElement;
      html.classList.remove(...allDoc, ...allNight);
      html.classList.add(...doc, ...night);
      document.body.classList.remove(...allBody, ...allNight);
      document.body.classList.add(...body, ...night);
      try {
        const value = PLATFORM[platform];
        if (value) globalThis.ankiPlatform = value;
        else delete globalThis.ankiPlatform;
      } catch {}
      const screen = SCREEN[platform] || SCREEN.desktop;
      const meta = document.querySelector('meta[name="viewport"]');
      if (meta) meta.setAttribute("content", "width=" + screen.width + ",initial-scale=1");
    };
    const applyContent = (html, templateIndex) => {
      const qa = document.getElementById("qa");
      if (!qa) return;
      qa.dispatchEvent(new Event("ankihelper:before-content"));
      document.body.className = document.body.className.replace(/\\bcard\\d+\\b/, "card" + (templateIndex + 1));
      qa.innerHTML = html;
      qa.querySelectorAll("script").forEach(old => {
        const fresh = document.createElement("script");
        for (const attr of old.attributes) fresh.setAttribute(attr.name, attr.value);
        fresh.textContent = old.textContent;
        old.replaceWith(fresh);
      });
      qa.dispatchEvent(new Event("ankihelper:after-content"));
    };
    window.addEventListener("message", event => {
      if (event.source !== window.parent) return;
      const data = event.data;
      if (!data) return;
      if (data.type === "ankihelper:appearance") applyAppearance(data.platform, data.nightMode);
      else if (data.type === "ankihelper:content" && typeof data.html === "string") applyContent(data.html, data.templateIndex);
    });
  })()</script>`
}

export function buildPreviewDocument(previewHtml: string, options: PreviewDocumentOptions = {}): string {
  const templateIndex = Math.max(0, options.templateIndex ?? 0)
  const platform = options.platform ?? 'desktop'
  const nightMode = options.nightMode ?? false
  const nightClasses = nightMode ? NIGHT_CLASSES[platform] : []
  const documentClasses = [...DOCUMENT_CLASSES[platform], ...nightClasses].join(' ')
  const bodyClasses = ['card', `card${templateIndex + 1}`, ...BODY_CLASSES[platform], ...nightClasses].join(' ')
  const screen = PREVIEW_SCREEN[platform]
  const ankiPlatform = ANKI_PLATFORM[platform]
  // Anki defines ankiPlatform before the card HTML, so template scripts can read it.
  const platformScript = ankiPlatform ? `<script>globalThis.ankiPlatform="${ankiPlatform}"</script>` : ''
  return `<!doctype html><html class="${documentClasses}"><head><meta name="viewport" content="width=${screen.width},initial-scale=1"><meta http-equiv="Content-Security-Policy" content="${previewContentSecurityPolicy}"><style>${REVIEWER_CSS}</style>${platformScript}</head><body class="${bodyClasses}"><div id="qa">${previewHtml}</div>${buildPreviewAudioScript()}${buildLiveUpdateScript()}</body></html>`
}
