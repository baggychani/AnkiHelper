# 백엔드 구조와 검증 방법

## 진입점

- [backend.py](../src/anki_helper/backend.py)의 `app`과 `main()`을 개발 실행과 Windows 백엔드가 공유한다. `create_app()`은 다른 작업 공간에 영향을 주지 않는 별도 앱을 만든다.
- [api_workspace.py](../src/anki_helper/api_workspace.py)의 `BackendState`가 열린 덱, 선택한 노트 유형, 다른 이름으로 저장할 필요가 있는지, 미리보기 토큰을 관리한다. 각 요청은 현재 앱의 상태를 주입받는다. 같은 앱에서 동시에 들어온 요청은 순서대로 처리한다.
- [anki_package.py](../src/anki_helper/anki_package.py)는 기존 Python 사용자를 위한 공개 함수와 자료형을 모아 둔다. 내부 모듈은 필요한 구현을 담당 모듈에서 직접 가져온다. 파일 편집과 미리보기 코드를 불러올 때 FastAPI 서버를 만들지 않는다.

## 기능별 코드 위치

| 작업 | HTTP 요청 처리 | 실제 데이터 처리 |
| --- | --- | --- |
| 열기·복사·저장 | [api_packages.py](../src/anki_helper/api_packages.py) | [package_io.py](../src/anki_helper/package_io.py), [collection_reader.py](../src/anki_helper/collection_reader.py), [collection_writer.py](../src/anki_helper/collection_writer.py) |
| TSV와 프로젝트 ZIP | [api_packages.py](../src/anki_helper/api_packages.py), [api_design.py](../src/anki_helper/api_design.py) | [project.py](../src/anki_helper/project.py) |
| 표 원본 검사와 열 연결 | [api_tables.py](../src/anki_helper/api_tables.py) | [tables.py](../src/anki_helper/tables.py) |
| 기존 노트 갱신과 범위 붙여넣기 | [api_bulk.py](../src/anki_helper/api_bulk.py) | [bulk_edit.py](../src/anki_helper/bulk_edit.py), [linked_xlsx.py](../src/anki_helper/linked_xlsx.py) |
| 노트 추가·복제·삭제와 실행 취소 | [api_bulk.py](../src/anki_helper/api_bulk.py), [api_notes.py](../src/anki_helper/api_notes.py) | [row_editing.py](../src/anki_helper/row_editing.py), [edit_history.py](../src/anki_helper/edit_history.py) |
| 열별 치환, 덱 이동과 태그 편집 | [api_bulk.py](../src/anki_helper/api_bulk.py) | [bulk_edit.py](../src/anki_helper/bulk_edit.py), [organization.py](../src/anki_helper/organization.py), [deck_writer.py](../src/anki_helper/deck_writer.py), [card_sync.py](../src/anki_helper/card_sync.py) |
| 필드·셀·노트 유형 편집 | [api_notes.py](../src/anki_helper/api_notes.py) | [note_editing.py](../src/anki_helper/note_editing.py), [templates.py](../src/anki_helper/templates.py) |
| 카드 미리보기와 디자인 파일 | [api_design.py](../src/anki_helper/api_design.py) | [preview.py](../src/anki_helper/preview.py), [templates.py](../src/anki_helper/templates.py), [design.py](../src/anki_helper/design.py) |
| 미디어 관리와 삭제 이력, 구간 재생 | [api_media.py](../src/anki_helper/api_media.py) | [media.py](../src/anki_helper/media.py), [media_history.py](../src/anki_helper/media_history.py), [media_references.py](../src/anki_helper/media_references.py) |
| 중복 비교·합치기와 데이터 정리 | [api_cleanup.py](../src/anki_helper/api_cleanup.py) | [cleanup.py](../src/anki_helper/cleanup.py) |
| 미디어 검사·중복 통합·일괄 변경 | [api_library.py](../src/anki_helper/api_library.py) | [library.py](../src/anki_helper/library.py) |
| 폴더 및 Azure 음성 연결 | [api_attachments.py](../src/anki_helper/api_attachments.py), [api_speech.py](../src/anki_helper/api_speech.py) | [attachments.py](../src/anki_helper/attachments.py), [azure_speech.py](../src/anki_helper/azure_speech.py), [speech_files.py](../src/anki_helper/speech_files.py) |

공통 자료형은 [models.py](../src/anki_helper/models.py)에 있다. [card_generation.py](../src/anki_helper/card_generation.py)는 카드 생성 조건을 판정하고 [card_sync.py](../src/anki_helper/card_sync.py)는 기존 카드와 학습 기록을 연결한다. 구체적인 처리 기준은 [카드 생성과 학습 기록 보호](card-generation.md)에 정리했다.

## 저장 흐름

1. `package_io.write_apkg_snapshot()`이 원본 파일의 변경 여부와 복구본 경로를 검사한다. 저장 중 새로 부여할 식별자가 편집 중인 덱에 먼저 반영되지 않도록 작업용 복사본을 만든다.
2. `collection_writer.write_collection()`이 임시 SQLite 파일에 노트 유형·필드·노트를 기록한다. 최종 ID가 정해지면 같은 트랜잭션에서 카드를 동기화한다.
3. [media_index.py](../src/anki_helper/media_index.py)가 수정한 데이터베이스와 미디어를 목적지와 같은 폴더의 임시 APKG에 쓴다. [apkg_codec.py](../src/anki_helper/apkg_codec.py)가 Zstandard 압축과 protobuf 필드 처리를 맡는다.
4. 임시 APKG를 다시 연다. `collection_reader.read_collection()`은 구형 JSON 또는 신형 테이블에서 노트 유형을 읽고 노트 ID, 값, 태그, 카드 인덱스를 같은 연결에서 구성한다.
5. 저장 전후 노트·필드·디자인·카드와 복습 기록 수를 대조한다. 원본이 변경되지 않았는지 백업 전후에 확인하고 검증된 파일을 최종 경로로 옮긴다.
6. API에서 저장에 성공하면 `BackendState.activate()`이 새 작업본을 선택하고 미리보기 토큰을 바꾼다. 사본 저장과 내보내기는 기존 작업 공간을 유지한다.

## 변경을 확인할 때

기존 덱의 표 작업은 현재 앱에서 마지막으로 검토한 내용만 한 번 반영할 수 있다. 원본 표의 파일 정보와 대상 노트 유형의 필드·행·식별자를 다시 확인하고 값이 달라졌으면 적용을 중단한다. 편집용 엑셀에는 원래 값이 숨김 시트에 포함된다. 비교할 때는 GUID를 사용하고, 일반 표는 사용자가 고른 필드를 모두 비교한다. 새 행의 GUID는 작업본에서 부여해 여러 번 사본을 내보내도 유지한다. 저장 전 작업 이력에는 변경된 행과 추가한 노트 정보만 남긴다.

| 확인할 동작 | 회귀 검사 |
| --- | --- |
| 표 → 미디어 → 프로젝트 → TSV·디자인 편집 → APKG 재저장 | [test_project_roundtrip_local.py](../tests/test_project_roundtrip_local.py) |
| 표 비교·붙여넣기·실행 취소·충돌 보류·반복 가져오기 | [test_bulk_edit.py](../tests/test_bulk_edit.py), [test_linked_xlsx.py](../tests/test_linked_xlsx.py), [test_bulk_roundtrip.py](../tests/test_bulk_roundtrip.py) |
| 노트 편집 이력, 카드와 복습 기록 보호 | [test_row_actions.py](../tests/test_row_actions.py), [test_note_delete_roundtrip.py](../tests/test_note_delete_roundtrip.py) |
| 2,000행 치환, 덱 이동·태그 편집과 공식 코어 가져오기 | [test_replace_notes.py](../tests/test_replace_notes.py), [test_organization.py](../tests/test_organization.py), [test_organization_roundtrip.py](../tests/test_organization_roundtrip.py) |
| 앱 사이 작업 공간 격리, 프로젝트 열기 실패, 저장 재시도, 조회 중 원본 유지 | [test_workspace_lifecycle.py](../tests/test_workspace_lifecycle.py) |
| 저장 실패, 원본 변경, 카드 삭제 승인과 복구 | [test_save_identity.py](../tests/test_save_identity.py), [test_apkg_protection.py](../tests/test_apkg_protection.py), [test_card_sync.py](../tests/test_card_sync.py) |
| 구형·신형 APKG를 공식 Anki에서 다시 열기 | [호환성 검증 보고서](compatibility-and-performance.md), `tests/test_*roundtrip.py` |
| 미리보기의 실제 음성 재생과 화면 전환 | [preview.browser.ts](../frontend/browser-tests/preview.browser.ts) |

테스트에서 파일 오류나 시각을 재현할 때는 해당 코드가 실제로 참조하는 이름을 바꾼다. 예를 들어 백업 경로는 `anki_helper.package_io._backup_dir`, 노트 수정 시각은 `anki_helper.collection_writer.datetime`에 있다. [로컬 실행과 테스트 방법](../README.md#개발-환경-준비)에서 기본 검사와 공식 코어 검사 환경을 확인할 수 있다.
