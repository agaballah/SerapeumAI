import shutil

import pytest

from scripts.verify_combined_managed_payload import verify


def test_combined_candidate_exact_payload_and_modified_file_rejection(tmp_path):
    app,ocr,runtime,dest=[tmp_path/name for name in ("app","ocr","runtime","installed")]
    for folder in (app,ocr,runtime,dest):
        folder.mkdir()
    (app/"SerapeumAI.exe").write_bytes(b"app")
    (ocr/"tesseract.exe").write_bytes(b"ocr")
    (runtime/"llama-server.exe").write_bytes(b"runtime")
    shutil.copyfile(app/"SerapeumAI.exe",dest/"SerapeumAI.exe")
    shutil.copytree(ocr,dest/"optional_tools"/"tesseract")
    shutil.copytree(runtime,dest/"managed_runtime")
    (dest/"managed-runtime.required").write_text("Pinned offline candidate")
    (dest/"Uninstall-SerapeumAI.exe").write_bytes(b"uninstall")
    setup=tmp_path/"setup.exe";setup.write_bytes(b"setup")
    def runtime_check(path): assert (path/"llama-server.exe").read_bytes()==b"runtime"
    result=verify(app,ocr,runtime,dest,setup,verify_runtime=runtime_check)
    assert (result["app"],result["ocr"],result["runtime"])==(1,1,1)
    (dest/"optional_tools"/"tesseract"/"tesseract.exe").write_bytes(b"modified")
    with pytest.raises(ValueError,match="Installed bytes differ"):
        verify(app,ocr,runtime,dest,setup,verify_runtime=runtime_check)
