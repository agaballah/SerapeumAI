import java.io.FileInputStream;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import org.apache.poi.hwpf.HWPFDocument;
import org.apache.poi.hwpf.extractor.WordExtractor;
import org.apache.poi.hslf.usermodel.*;
/** Dev-only independent source reader; no application dependency. */
public class LegacyOfficeOracle {
 static void emit(String k,int id,String v) {
  if(v!=null && !v.isBlank()) System.out.println(k+"\t"+id+"\t"+Base64.getEncoder().encodeToString(v.getBytes(StandardCharsets.UTF_8)));
 }
 public static void main(String[] args) throws Exception {
  try(var in=new FileInputStream(args[0])) {
   if(args[0].endsWith(".doc")){
    try(var doc=new HWPFDocument(in);var ex=new WordExtractor(doc)){
     int i=0;
     for(String s:ex.getParagraphText()) emit("body",++i,s);
     emit("header",1,ex.getHeaderText());emit("footer",1,ex.getFooterText());
     i=0;for(String s:ex.getFootnoteText())emit("footnote",++i,s);
     i=0;for(String s:ex.getEndnoteText())emit("endnote",++i,s);
    }
   } else {
    try(var ppt=new HSLFSlideShow(in)){
     int i=0;
     for(var slide:ppt.getSlides()){
      ++i;
      for(var group:slide.getTextParagraphs()) {
       StringBuilder s=new StringBuilder();
       for(var para:group){for(var run:para.getTextRuns())s.append(run.getRawText());s.append("\n");}
       emit("slide",i,s.toString());
      }
      var hf=slide.getHeadersFooters();
      if(hf!=null){if(hf.isFooterVisible())emit("slide_footer",i,hf.getFooterText());if(hf.isDateTimeVisible())emit("slide_datetime",i,hf.getDateTimeText());}
      var notes=slide.getNotes();
      if(notes!=null)for(var group:notes.getTextParagraphs()){
       StringBuilder s=new StringBuilder();for(var para:group){for(var run:para.getTextRuns())s.append(run.getRawText());s.append("\n");}
       emit("notes",i,s.toString());
      }
     }
    }
   }
  }
 }
}
