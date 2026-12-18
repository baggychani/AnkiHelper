type Voice = { name: string; locale: string; display_name: string; gender: string }

// Use the recognizable part of ShortName even when Azure returns the name in a local script.
const koreanNames: Record<string, string> = {
  Aarti: '아르티', Aarav: '아라브', Aaditya: '아디티야', Aditya: '아디티야', Ananya: '아난야',
  Arjun: '아르준', Kavya: '카브야', Kunal: '쿠날', Madhur: '마두르', Manish: '마니시',
  Rehaan: '레한', Samaira: '사마이라', Swara: '스와라', Shweta: '슈웨타',
  Neerja: '니르자', Prabhat: '프라바트', Thilini: '틸리니', Sameera: '사미라',
  Pallavi: '팔라비', Valluvar: '발루바르',
  SunHi: '선희', InJoon: '인준', BongJin: '봉진', GookMin: '국민', JiMin: '지민', SeoHyeon: '서현',
  SoonBok: '순복', YuJin: '유진', Hyunsu: '현수',
  Nanami: '나나미', Keita: '게이타', Aoi: '아오이', Daichi: '다이치', Mayu: '마유',
  Naoki: '나오키', Shiori: '시오리', Masaru: '마사루',
  Xiaoxiao: '샤오샤오', Xiaoyi: '샤오이', Xiaochen: '샤오천', Xiaohan: '샤오한', Xiaomeng: '샤오멍',
  Xiaomo: '샤오모', Xiaorui: '샤오루이', Xiaoshuang: '샤오솽', Xiaoxuan: '샤오쉬안', Xiaoyan: '샤오옌',
  Xiaoyou: '샤오유', Xiaozhen: '샤오전', Yunxi: '윈시', Yunjian: '윈젠', Yunyang: '윈양',
  Yunfeng: '윈펑', Yunhao: '윈하오', Yunxia: '윈샤', Yunye: '윈예',
  HsiaoChen: '샤오천', HsiaoYu: '샤오위', YunJhe: '윈저',
  Svetlana: '스베틀라나', Dmitry: '드미트리', Dariya: '다리야', Ahmet: '아흐메트', Emel: '에멜',
  Vlasta: '블라스타', Antonin: '안토닌', Elsa: '엘사', Diego: '디에고', Isabella: '이사벨라',
  Denise: '드니즈', Henri: '앙리', Katja: '카티아', Conrad: '콘라트', Elvira: '엘비라', Alvaro: '알바로',
  Ava: '에이바', Andrew: '앤드루', Emma: '에마', Brian: '브라이언', Jenny: '제니', Aria: '아리아',
  Guy: '가이', Ana: '아나', Brandon: '브랜던', Christopher: '크리스토퍼', Cora: '코라', Davis: '데이비스',
  Elizabeth: '엘리자베스', Eric: '에릭', Jacob: '제이컵', Jane: '제인', Jason: '제이슨', Michelle: '미셸',
  Monica: '모니카', Nancy: '낸시', Roger: '로저', Sara: '세라', Steffan: '스테판', Tony: '토니',
  Sonia: '소니아', Ryan: '라이언', Libby: '리비', Natasha: '나타샤', William: '윌리엄',
}

function speaker(voice: Voice) {
  const short = voice.name.slice(voice.locale.length + 1).replace(/Neural$/, '')
  const [name, model] = short.split(':')
  const id = name.replace(/(Multilingual|Dialects)$/, '')
  const local = voice.display_name.trim()
  const label = /^[가-힣 ]+$/.test(local) ? local : koreanNames[id] ?? '화자'
  const variant = [
    name.endsWith('Multilingual') && '다국어',
    name.endsWith('Dialects') && '방언',
    model?.includes('HD') && '고음질',
  ].filter(Boolean).join(' ')
  return variant ? `${label} (${variant})` : label
}

export function voiceLabel(voice: Voice, peers: Voice[] = []): string {
  const name = speaker(voice)
  const gender = voice.gender === 'Female' ? '여성' : voice.gender === 'Male' ? '남성' : ''
  // New names and model variants can share a Korean label. Number only those siblings.
  const matches = peers.filter(v => v.locale === voice.locale && v.gender === voice.gender && speaker(v) === name)
  const number = matches.length > 1 ? matches.findIndex(v => v.name === voice.name) + 1 : 0
  return [number ? `${name} ${number}` : name, gender].filter(Boolean).join(' · ')
}

const samples: Record<string, string> = {
  hi: 'नमस्ते! आज मौसम बहुत अच्छा है।', si: 'ආයුබෝවන්! අද කාලගුණය හරිම ලස්සනයි.',
  ta: 'வணக்கம்! இன்று வானிலை மிகவும் நன்றாக இருக்கிறது.', ko: '안녕하세요. 오늘은 날씨가 참 좋네요.',
  ja: 'こんにちは。今日はいい天気ですね。', zh: '你好，今天天气真好！', yue: '你好，今日天氣真係好好呀！',
  en: 'Hello! What a beautiful day it is.', ru: 'Здравствуйте! Сегодня прекрасная погода.',
  tr: 'Merhaba, bugün hava çok güzel.', cs: 'Dobrý den, dnes je moc hezky.',
  it: 'Ciao, oggi è una bella giornata.', es: '¡Hola! Hoy hace muy buen tiempo.',
  de: 'Hallo! Heute ist das Wetter schön.', fr: 'Bonjour, il fait très beau aujourd’hui.',
  pt: 'Olá! Hoje está um lindo dia.', ar: 'مرحبًا، الطقس جميل اليوم.',
  vi: 'Xin chào! Hôm nay trời đẹp quá.', th: 'สวัสดี วันนี้อากาศดีมาก',
  id: 'Halo! Cuaca hari ini sangat cerah.', pl: 'Dzień dobry! Dzisiaj jest piękna pogoda.',
  nl: 'Hallo, wat een mooie dag vandaag!', uk: 'Вітаю! Сьогодні чудова погода.',
}

export function defaultSample(locale: string): string {
  if (/^zh-(HK|MO)/i.test(locale)) return samples.yue
  if (/^zh-(TW|Hant)/i.test(locale)) return '你好，今天天氣真好！'
  // Digits can be spoken in a locale we do not yet have a sentence for.
  return samples[locale.split('-')[0].toLowerCase()] ?? '1, 2, 3, 4, 5.'
}

/** 읽기 속도 0 → "1.0×", 10 → "1.1×", 25 → "1.25×" */
export function speedLabel(rate: number): string {
  const value = 1 + rate / 100
  return (Number.isInteger(rate / 10) ? value.toFixed(1) : value.toFixed(2)) + '×'
}
