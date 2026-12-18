export const fieldClass = 'block h-9 w-full min-w-0 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 outline-indigo-500 disabled:bg-slate-50'
export const labelClass = 'flex min-w-0 flex-col gap-1.5 text-[13px] font-medium text-slate-700'

/** 넣을 필드에 이미 내용이 있을 때: 값 · 이름 · 도움말 */
export const policies = [
  ['empty', '건너뛰기', '넣을 필드가 비어 있는 노트만 채웁니다.'],
  ['refresh', '앱이 만든 음성만 다시 만들기', '빈 노트를 채우고, 이 앱이 만든 음성 하나만 있는 노트는 새 설정으로 다시 만듭니다. 직접 넣은 음성은 그대로 둡니다.'],
  ['append', '뒤에 추가', '기존 내용은 그대로 두고 음성을 뒤에 붙입니다.'],
] as const
