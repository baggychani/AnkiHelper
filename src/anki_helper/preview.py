"""Render Anki card previews and resolve local assets for the isolated reviewer."""

from __future__ import annotations

import base64
import html
import json
import re
import zipfile
from functools import partial
from typing import Literal
from urllib.parse import quote

from .apkg_codec import decode_media_payload
from .card_generation import cloze_card_ordinal, cloze_numbers
from .media_references import SCRIPT_CONTENT, SCRIPT_STRING, media_reference_filename
from .models import DeckPackage, NoteType, Template
from .templates import cloze_ordinals, render_template

_sound_marker = re.compile(
    r"<span class=(?P<class_quote>[\"'])sound(?P=class_quote)\s+"
    r"(?:(?:data-anki-autoplay=(?P<autoplay_quote>[\"'])(?P<autoplay>.*?)(?P=autoplay_quote))\s+)?"
    r"data-sound=(?P<value_quote>[\"'])(?P<filename>.*?)(?P=value_quote)>.*?</span>",
    re.DOTALL,
)
_tts_marker = re.compile(
    r"<span class=(?P<class_quote>[\"'])tts(?P=class_quote)\s+"
    r"data-tts=(?P<value_quote>[\"'])(?P<spoken>.*?)(?P=value_quote)></span>",
    re.DOTALL,
)
# Anki Desktop / AnkiDroid replay control markup (reviewer.scss defaults).
_replay_svg = (
    "<svg class='playImage' viewBox='0 0 64 64' version='1.1' aria-hidden='true'>"
    "<circle cx='32' cy='32' r='29'/>"
    "<path d='M56.502,32.301l-37.502,20.101l0.329,-40.804l37.173,20.703Z'/>"
    "</svg>"
)
REPLAY_BUTTON_CSS = (
    ".replay-button{text-decoration:none;display:inline-flex;vertical-align:middle;margin:3px;"
    "cursor:pointer;border:none;background:none;padding:0;font:inherit}"
    ".replay-button span{display:inline-flex;vertical-align:middle;padding:5px}"
    ".replay-button svg{display:inline;width:1em;height:1em;min-width:32px;min-height:32px}"
    ".replay-button svg circle{fill:#fff;stroke:#414141}"
    ".replay-button svg path{fill:#414141}"
    ".replay-button.playing svg circle{fill:#414141;stroke:#414141}"
    ".replay-button.playing svg path{fill:#fff}"
    ".replay-button:disabled{opacity:.5;cursor:default}"
)
_preview_url_attribute = re.compile(
    r"(?P<prefix>(?<![\w.])(?:src|poster|href)\s*=\s*)(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)
_css_url = re.compile(
    r"url\(\s*(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^)\s]+))\s*\)",
    re.IGNORECASE,
)
_css_import = re.compile(r"(?P<prefix>@import\s+)(?P<quote>[\"'])(?P<url>.*?)(?P=quote)", re.IGNORECASE)
_srcset_attribute = re.compile(
    r"(?P<prefix>(?<![\w.])srcset\s*=\s*)(?:(?P<quote>[\"'])(?P<quoted>.*?)(?P=quote)|(?P<bare>[^\s>]+))",
    re.IGNORECASE,
)


def embed_preview_media(
    markup: str,
    *,
    package: DeckPackage | None,
    media_base_url: str,
    preview_token: str,
) -> str:
    """Resolve referenced APKG assets inside the isolated preview iframe.

    Card previews live in an ``srcDoc`` iframe, where a template reference such
    as ``<img src="_logo.svg">`` has no APKG media directory to resolve from.
    Absolute local API URLs work for pending files too, without copying large
    images, videos, or fonts into every preview response. The runtime resolver
    also handles template JavaScript such as ``image.src = "_logo.svg"``.
    """
    if package is None:
        return markup

    media_by_name = {
        filename: stored_name
        for stored_name, original_name in package.media.items()
        if (filename := media_reference_filename(original_name)) is not None
    }
    stylesheet_urls: dict[str, str | None] = {}
    stylesheet_stack: set[str] = set()
    archive: zipfile.ZipFile | None = None

    def media_url(value: str) -> str | None:
        filename = media_reference_filename(value)
        stored_name = media_by_name.get(filename or "")
        if stored_name is None:
            return None
        return f"{media_base_url.rstrip('/')}/api/preview-media/{preview_token}/{quote(stored_name, safe='')}"

    def stylesheet_url(value: str) -> str | None:
        """Inline local CSS after rewriting its own local asset references."""
        filename = media_reference_filename(value)
        if filename is None or not filename.casefold().endswith(".css"):
            return None
        if filename in stylesheet_urls:
            return stylesheet_urls[filename]
        if filename in stylesheet_stack:
            return None
        stored_name = media_by_name.get(filename)
        if stored_name is None:
            stylesheet_urls[filename] = None
            return None
        stylesheet_stack.add(filename)
        try:
            staged_path = package.pending_media.get(stored_name)
            if staged_path and staged_path.is_file():
                payload = staged_path.read_bytes()
            else:
                nonlocal archive
                if stored_name not in package.archive_entries:
                    stylesheet_urls[filename] = None
                    return None
                if archive is None:
                    archive = zipfile.ZipFile(package.source)
                payload = decode_media_payload(archive.read(stored_name))
            stylesheet = payload.decode("utf-8-sig")
            stylesheet = _css_import.sub(replace_css_import, stylesheet)
            stylesheet = _css_url.sub(replace_css_url, stylesheet)
            result = f"data:text/css;base64,{base64.b64encode(stylesheet.encode('utf-8')).decode('ascii')}"
            stylesheet_urls[filename] = result
            return result
        except (OSError, UnicodeDecodeError, KeyError, zipfile.BadZipFile):
            stylesheet_urls[filename] = None
            return None
        finally:
            stylesheet_stack.discard(filename)

    def replace_src(match: re.Match[str]) -> str:
        raw = match.group("quoted") or match.group("bare")
        value = stylesheet_url(raw) if "href" in match.group("prefix").casefold() else None
        value = value or media_url(raw)
        return f'{match.group("prefix")}"{value}"' if value else match.group(0)

    def replace_css_url(match: re.Match[str]) -> str:
        value = media_url(match.group("quoted") or match.group("bare"))
        return f'url("{value}")' if value else match.group(0)

    def replace_css_import(match: re.Match[str]) -> str:
        value = stylesheet_url(match.group("url")) or media_url(match.group("url"))
        return f'{match.group("prefix")}"{value}"' if value else match.group(0)

    def replace_srcset(match: re.Match[str]) -> str:
        raw = match.group("quoted") or match.group("bare")
        values = []
        for candidate in raw.split(","):
            parts = candidate.strip().split(maxsplit=1)
            if not parts:
                continue
            value = media_url(parts[0]) or parts[0]
            values.append(" ".join((value, *parts[1:])))
        return f'{match.group("prefix")}"{", ".join(values)}"'

    def replace_script_strings(text: str) -> str:
        """Rewrite media filenames inside template scripts before they assign img.src."""

        def script_replacer(match: re.Match[str]) -> str:
            body = match.group("body")

            def string_replacer(string_match: re.Match[str]) -> str:
                quote_char = string_match.group("quote")
                raw = string_match.group("value")
                value = stylesheet_url(raw) or media_url(raw)
                if value is None:
                    return string_match.group(0)
                escaped = value.replace("\\", "\\\\").replace(quote_char, f"\\{quote_char}")
                return f"{quote_char}{escaped}{quote_char}"

            new_body = SCRIPT_STRING.sub(string_replacer, body)
            return match.group(0) if new_body == body else match.group(0).replace(body, new_body, 1)

        return SCRIPT_CONTENT.sub(script_replacer, text)

    def replace_tts(match: re.Match[str]) -> str:
        # Anki synthesizes {{tts}} on demand; keep the control's footprint and
        # say plainly that the Helper cannot speak it.
        spoken = html.unescape(match.group("spoken")).strip()
        label = f"TTS 자리: {spoken}" if spoken else "TTS 자리"
        return (
            "<button type='button' class='replay-button soundLink anki-tts' disabled "
            f"title='미리보기에서는 TTS를 재생하지 않습니다.' aria-label='{html.escape(label, quote=True)}'>"
            f"<span>{_replay_svg}</span></button>"
        )

    def replace_sound(match: re.Match[str]) -> str:
        filename = html.unescape(match.group("filename"))
        value = media_url(filename)
        if value is None:
            return f"<span class='sound'>🔊 {html.escape(filename)}</span>"
        autoplay = " data-autoplay='false'" if match.group("autoplay") == "false" else ""
        return (
            "<button type='button' class='replay-button anki-audio sound' "
            f"data-audio='{value}'{autoplay} aria-pressed='false' aria-label='음성 재생'><span>{_replay_svg}</span></button>"
        )

    def runtime_resolver(scope: str | None) -> str:
        """Map dynamic DOM media assignments before template scripts execute.

        A template script can build a filename at runtime, so a card that has
        one gets the whole media map.  Cards without a script only ever touch
        the names written in their own markup, and a deck with thousands of
        media files should not ship all of them into every preview.
        """
        selected = media_by_name
        if scope is not None:
            selected = {
                filename: stored_name
                for filename, stored_name in media_by_name.items()
                # Markup can spell a name plainly or percent-encoded.
                if filename in scope or quote(filename) in scope or quote(filename, safe="") in scope
            }
        urls = {
            filename: f"{media_base_url.rstrip('/')}/api/preview-media/{preview_token}/{quote(stored_name, safe='')}"
            for filename, stored_name in selected.items()
        }
        for filename in selected:
            if filename.casefold().endswith(".css"):
                urls[filename] = stylesheet_url(filename) or urls[filename]
        serialized = json.dumps(urls, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
        return f"""<script>(function(){{
let assets={serialized};
// The same iframe survives a flip. Keep one set of DOM hooks and one observer,
// and replace the lookup table before the new card's own scripts execute.
if(window.__ankiHelperUpdateAssets){{
  window.__ankiHelperUpdateAssets(assets);
  return;
}}
// Anki keeps Storage on the reviewer window while only #qa is replaced.
// Reuse the same buckets when this script is injected again on a flip.
const cardState=window.__ankiHelperCardState||(window.__ankiHelperCardState={{session:Object.create(null),local:Object.create(null)}});
const storageFor=bucket=>({{
  get length(){{return Object.keys(bucket).length;}},
  key:index=>Object.keys(bucket)[index]??null,
  getItem:key=>{{const value=bucket[String(key)];return value===undefined?null:value;}},
  setItem:(key,value)=>{{bucket[String(key)]=String(value);}},
  removeItem:key=>{{delete bucket[String(key)];}},
  clear:()=>{{for(const key of Object.keys(bucket))delete bucket[key];}},
}});
try{{
  Object.defineProperty(window,"sessionStorage",{{configurable:true,value:storageFor(cardState.session)}});
  Object.defineProperty(window,"localStorage",{{configurable:true,value:storageFor(cardState.local)}});
}}catch(_error){{}}
try{{
  Object.defineProperty(Document.prototype,"baseURI",{{configurable:true,get:()=>"https://preview.invalid/"}});
}}catch(_error){{}}
const leaf=value=>{{
  const plain=String(value).split(/[?#]/,1)[0].replace(/\\\\/g,"/");
  const name=plain.split("/").filter(Boolean).pop()||plain;
  try{{return decodeURIComponent(name);}}catch(_error){{return name;}}
}};
const resolve=value=>{{
  if(typeof value!=="string")return value;
  if(assets[value])return assets[value];
  const plain=value.split(/[?#]/,1)[0];
  if(assets[plain])return assets[plain];
  let filename=leaf(plain);
  try{{filename=decodeURIComponent(new URL(plain,"https://preview.invalid/").pathname.split("/").filter(Boolean).pop()||filename);}}catch(_error){{}}
  return assets[filename]||assets[leaf(plain)]||value;
}};
const resolveSrcset=value=>typeof value==="string"?value.split(",").map(candidate=>{{const parts=candidate.trim().split(/\\s+/,2);return [resolve(parts[0]),parts[1]].filter(Boolean).join(" ");}}).join(", "):value;
const resolveCss=value=>typeof value==="string"?value.replace(/url\\((['\\"]?)(.*?)\\1\\)/g,(_match,quote,url)=>`url(${{quote}}${{resolve(url)}}${{quote}})`):value;
const patch=(prototype,property,map=resolve)=>{{
  try{{
    let descriptor,target=prototype;
    while(target&&target!==Object.prototype){{
      descriptor=Object.getOwnPropertyDescriptor(target,property);
      if(descriptor)break;
      target=Object.getPrototypeOf(target);
    }}
    if(!descriptor||typeof descriptor.get!=="function"||typeof descriptor.set!=="function")return;
    Object.defineProperty(prototype,property,{{configurable:true,enumerable:!!descriptor.enumerable,get:descriptor.get,set(value){{descriptor.set.call(this,map(value));}}}});
  }}catch(_error){{}}
}};
patch(HTMLImageElement.prototype,"src");
patch(HTMLAudioElement.prototype,"src");
patch(HTMLVideoElement.prototype,"src");
patch(HTMLSourceElement.prototype,"src");
patch(HTMLImageElement.prototype,"srcset",resolveSrcset);
patch(HTMLVideoElement.prototype,"poster");
patch(HTMLLinkElement.prototype,"href");
for(const property of ["background","backgroundImage","borderImage","content","cursor","listStyle","mask","maskImage"])
  patch(CSSStyleDeclaration.prototype,property,resolveCss);
try{{
  const nativeSetProperty=CSSStyleDeclaration.prototype.setProperty;
  CSSStyleDeclaration.prototype.setProperty=function(name,value,priority){{
    return nativeSetProperty.call(this,name,resolveCss(value),priority);
  }};
}}catch(_error){{}}
try{{
  const setAttribute=Element.prototype.setAttribute;
  Element.prototype.setAttribute=function(name,value){{
    const attribute=String(name).toLowerCase();
    const next=attribute==="srcset"?resolveSrcset(value):["src","poster","href"].includes(attribute)?resolve(value):attribute==="style"?resolveCss(value):value;
    return setAttribute.call(this,name,next);
  }};
}}catch(_error){{}}
const rewriteElement=element=>{{
  if(!(element instanceof Element))return;
  for(const name of ["src","srcset","poster","href"]){{
    if(element.hasAttribute(name)){{const current=element.getAttribute(name);const next=name==="srcset"?resolveSrcset(current):resolve(current);if(next!==current)element.setAttribute(name,next);}}
  }}
  if(element.hasAttribute("style")){{const current=element.getAttribute("style");const next=resolveCss(current);if(next!==current)element.setAttribute("style",next);}}
  if(element instanceof HTMLStyleElement){{const next=resolveCss(element.textContent);if(next!==element.textContent)element.textContent=next;}}
}};
const rewriteTree=element=>{{
  if(!(element instanceof Element))return;
  rewriteElement(element);
  element.querySelectorAll("[src],[srcset],[poster],[href],[style],style").forEach(rewriteElement);
}};
try{{
  new MutationObserver(records=>records.forEach(record=>{{
    if(record.type==="attributes")rewriteElement(record.target);
    else if(record.target instanceof HTMLStyleElement)rewriteElement(record.target);
    else record.addedNodes.forEach(rewriteTree);
  }})).observe(document.documentElement,{{childList:true,subtree:true,attributes:true,attributeFilter:["src","srcset","poster","href","style"]}});
}}catch(_error){{}}
try{{rewriteTree(document.documentElement);}}catch(_error){{}}
try{{
  const originalFetch=window.fetch.bind(window);
  window.fetch=(input,...rest)=>originalFetch(typeof input==="string"?resolve(input):input instanceof URL?new URL(resolve(input.href)):input,...rest);
}}catch(_error){{}}
window.__ankiHelperResolveMediaUrl=resolve;
window.__ankiHelperUpdateAssets=next=>{{
  assets=next;
  rewriteTree(document.getElementById("qa"));
}};
}})();</script>"""

    try:
        scope = None if SCRIPT_CONTENT.search(markup) else markup
        markup = _sound_marker.sub(replace_sound, markup)
        markup = _tts_marker.sub(replace_tts, markup)
        markup = _preview_url_attribute.sub(replace_src, markup)
        markup = _srcset_attribute.sub(replace_srcset, markup)
        markup = _css_import.sub(replace_css_import, markup)
        markup = replace_script_strings(markup)
        return runtime_resolver(scope) + _css_url.sub(replace_css_url, markup)
    finally:
        if archive is not None:
            archive.close()


def special_field_values(
    note_type: NoteType,
    template: Template,
    note_index: int,
    ordinal: int = 0,
    *,
    package: DeckPackage | None,
) -> dict[str, str]:
    """Use the previewed card's deck and flag, including after moving its note."""
    deck = (package.deck_name if package else None) or "기본"
    tags = ""
    flag = 0
    if package:
        stored = package.note_tags.get(note_type.id, [])
        if note_index < len(stored):
            tags = stored[note_index]
        ids = package.note_ids.get(note_type.id, [])
        nid = ids[note_index] if note_index < len(ids) else None
        siblings = package.card_index.by_note.get(nid, []) if nid is not None else []
        card = next((c for c in siblings if c.ordinal == ordinal), None)
        if card:
            flag = card.flags & 7
            deck = package.card_index.decks.get(card.did, deck)
        else:
            home = min(siblings, key=lambda c: c.ordinal).home if siblings else note_type.copy_decks.get(note_index)
            if not note_type.is_cloze and note_type.deck_overrides.get(ordinal) in package.card_index.decks:
                home = note_type.deck_overrides[ordinal]
            deck = package.card_index.decks.get(home, deck)
        if note_index in note_type.moved_decks:
            deck = package.card_index.decks[note_type.moved_decks[note_index]]
    return {
        "Type": note_type.name,
        "Card": template.name,
        "Deck": deck,
        "Subdeck": deck.split("::")[-1],
        "Tags": html.escape(tags),
        "CardFlag": f"flag{flag}",
    }


def render_card_preview(
    note_type: NoteType,
    *,
    package: DeckPackage | None,
    media_base_url: str,
    preview_token: str,
    template_index: int,
    side: Literal["front", "back"],
    note_index: int,
    cloze_ordinal: int,
) -> dict:
    """Render the selected side and return the cloze choices for this note."""
    resolved_index = note_index % len(note_type.notes) if note_type.notes else 0
    values = note_type.notes[resolved_index] if note_type.notes else [""] * len(note_type.fields)
    template = note_type.templates[template_index]
    ordinals = cloze_numbers(values) if note_type.is_cloze else cloze_ordinals(template, note_type.fields, values)
    active_ordinal = cloze_ordinal if cloze_ordinal in ordinals else (ordinals[0] if ordinals else 1)
    card_ordinal = cloze_card_ordinal(active_ordinal) if note_type.is_cloze else template_index
    special_values = special_field_values(note_type, template, resolved_index, card_ordinal, package=package)
    render = partial(
        render_template,
        fields=note_type.fields,
        values=values,
        special_values=special_values,
        cloze_ordinal=active_ordinal,
    )
    front = render(template.front)
    body = front if side == "front" else render(template.back, front_html=front, is_answer=True)
    helper_css = (
        f"{REPLAY_BUTTON_CSS}"
        ".anki-audio:not(.replay-button){display:inline-grid;place-items:center;width:36px;height:36px;"
        "margin:0 0 0 10px;border:1px solid #f4b183;border-radius:999px;background:#fff7ef;color:#d44709;"
        "font:700 16px/1 system-ui,sans-serif;cursor:pointer}"
        ".anki-audio.playing:not(.replay-button){background:#d44709;color:#fff}"
    )
    markup = f"<style>{helper_css}{note_type.css}</style>{body}"
    return {
        "html": embed_preview_media(
            markup,
            package=package,
            media_base_url=media_base_url,
            preview_token=preview_token,
        ),
        "cloze_ordinals": ordinals,
        "cloze_ordinal": active_ordinal if ordinals else 0,
    }
