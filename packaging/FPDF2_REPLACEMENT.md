# PDF report library — distribution source policy

The controlled candidate uses fpdf2 2.9.0, LGPL-3.0-only, with the separately
licensed sRGB2014 ICC profile. Exact library source: the fpdf2-2.9.0.tar.gz
archive in the corresponding-source manifest. The original upstream source,
license text, separate ICC notice and all actual installed third-party notices
must accompany distribution under the applicable terms. See
https://www.gnu.org/licenses/lgpl-3.0.html (section 4). A candidate is not a release.

The intended one-folder Windows package collects the fpdf package as external
Python source rather than in the application's PYZ archive, using PyInstaller's
module_collection_mode = "py". To use a compatible modified library, close
SerapeumAI, retain a backup of the installed external fpdf directory and
replace its source/data with the compatible modified fpdf package (including
its notices), then restart and run a local PDF-report check. The intended
directory is the installed application's _internal/fpdf; the final installed
layout must be confirmed in the clean offline Windows acceptance. No user
should need Visual Studio or an internet connection for that operation.
The final distribution must not prohibit the modification or reverse
engineering permitted by LGPL for debugging those modifications. The
external source files, actual replacement and successful local report,
corresponding source delivery and complete license/combined-work notice
obligations are mandatory final release evidence, not claimed by this recipe.

RapidOCR/ONNX optional source reviewer and the new dedicated IFC source
register lane remain disabled in the frozen product until specifically
qualified. The separately controlled base IFC reader is not replaced by
these optional lanes.
