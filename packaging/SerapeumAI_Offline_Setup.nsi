Unicode true
!include "MUI2.nsh"
!include "x64.nsh"

!ifndef APP_STAGE
  !error "Pass APP_STAGE with the exact verified package directory."
!endif
!ifndef OCR_STAGE
  !error "Pass OCR_STAGE with the exact vetted app-local Tesseract files."
!endif
!ifndef OUTPUT_EXE
  !error "Pass OUTPUT_EXE with the staged branch-only output path."
!endif
!ifndef PACKAGE_TAG
  !error "Pass PACKAGE_TAG to isolate the candidate version."
!endif

Name "SerapeumAI Offline Setup (branch candidate)"
OutFile "${OUTPUT_EXE}"
InstallDir "$LOCALAPPDATA\SerapeumAI\Candidate-${PACKAGE_TAG}"
RequestExecutionLevel user
!ifdef LOCAL_RUNTIME_STAGE
; The internal full CPU kit contains already quantized model weights.
; Prefer fast per-file compression for this repeated installation proof.
; Exact installed-file hash verification is unchanged.
SetCompressor zlib
!else
SetCompressor /SOLID lzma
!endif
ShowInstDetails show
!define MUI_ABORTWARNING
!ifdef LOCAL_RUNTIME_STAGE
!define MUI_WELCOMEPAGE_TEXT "Installs SerapeumAI and its verified app-local CPU runtime and internal candidate model without internet. Python is included. OCR installs Tesseract and Arabic/English data only in this app folder. No external provider, account or project changes."
!else
!define MUI_WELCOMEPAGE_TEXT "Installs the SerapeumAI application locally without internet. Python is already included in the app. Optional OCR installs Tesseract and Arabic/English data only in this app folder. No shared system settings or project files are changed."
!endif
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "A 64-bit Windows computer is required." /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
FunctionEnd

Section "SerapeumAI desktop application" SEC_APP
  SectionIn RO
  IfFileExists "$INSTDIR\*" 0 app_install_ok
  MessageBox MB_ICONSTOP "Choose a new empty folder. This setup does not replace an existing installation or move project data." /SD IDOK
  SetErrorLevel 3
  Abort
  app_install_ok:
  SetOutPath "$INSTDIR"
  File /r "${APP_STAGE}\*"
  WriteUninstaller "$INSTDIR\Uninstall-SerapeumAI.exe"
  CreateShortCut "$DESKTOP\SerapeumAI-${PACKAGE_TAG}.lnk" "$INSTDIR\SerapeumAI.exe"
  CreateDirectory "$SMPROGRAMS\SerapeumAI"
  CreateShortCut "$SMPROGRAMS\SerapeumAI\SerapeumAI-${PACKAGE_TAG}.lnk" "$INSTDIR\SerapeumAI.exe"
SectionEnd

!ifdef LOCAL_RUNTIME_STAGE
Section "App-owned offline CPU runtime (internal candidate)" SEC_RUNTIME
  SectionIn RO
  SetOutPath "$INSTDIR\managed_runtime"
  File /r "${LOCAL_RUNTIME_STAGE}\*"
  ; Persistent requirement marker remains even if an asset is removed.
  FileOpen $0 "$INSTDIR\managed-runtime.required" w
  FileWrite $0 "Pinned offline candidate; model development deferred.$\r$\n"
  FileClose $0
SectionEnd
!endif

Section "OCR for scanned files (English and Arabic)" SEC_OCR
  SetOutPath "$INSTDIR\optional_tools\tesseract"
  File /r "${OCR_STAGE}\*"
SectionEnd

Section "Uninstall"
  ; Never recursively remove the application root or any project directory.
  ; App-local state remains preserved; remove executable and dedicated OCR payload only.
  Delete "$DESKTOP\SerapeumAI-${PACKAGE_TAG}.lnk"
  Delete "$SMPROGRAMS\SerapeumAI\SerapeumAI-${PACKAGE_TAG}.lnk"
  RMDir "$SMPROGRAMS\SerapeumAI"
  Delete "$INSTDIR\SerapeumAI.exe"
  Delete "$INSTDIR\Uninstall-SerapeumAI.exe"
  RMDir /r "$INSTDIR\optional_tools\tesseract"
  RMDir "$INSTDIR\optional_tools"
  ; Leave other components in place until safe uninstall manifest acceptance.
SectionEnd
