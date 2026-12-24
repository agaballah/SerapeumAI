import java.io.*;
import java.util.*;
import java.nio.file.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.poi.hwpf.HWPFDocument;
import org.apache.poi.hwpf.model.FieldsDocumentPart;
import org.apache.poi.hwpf.usermodel.Field;
import org.apache.poi.hwpf.usermodel.Range;
class PoiLegacyDocFieldOracle {
 public static void main(String[] args) throws Exception {
  Map<String,Object> result=new LinkedHashMap<>();
  for(String path:args)try(HWPFDocument doc=new HWPFDocument(new FileInputStream(path))) {
   List<Map<String,Object>> rows=new ArrayList<>();
   for(FieldsDocumentPart p:FieldsDocumentPart.values()) {
    Range r=switch(p.name()){
     case "MAIN" -> doc.getRange();
     case "HEADER" -> doc.getHeaderStoryRange();
     case "FOOTNOTES" -> doc.getFootnoteRange();
     case "ENDNOTES" -> doc.getEndnoteRange();
     case "ANNOTATIONS" -> doc.getCommentsRange();
     case "TEXTBOX" -> doc.getMainTextboxRange();
     default -> null;
    };
    for(Field f:doc.getFields().getFields(p)) {
     if(!Set.of(21,22,23,31,32).contains(f.getType()))continue;
     Map<String,Object> row=new LinkedHashMap<>();row.put("part",p.name());row.put("type",f.getType());
     row.put("begin",f.getMarkStartOffset());row.put("end",f.getMarkEndOffset());
     row.put("separator",f.hasSeparator()?f.getMarkSeparatorOffset():null);
     String story=r!=null?r.text():p.name().equals("HEADER_TEXTBOX")?doc.getOverallRange().text().substring(doc.getMainTextboxRange().getEndOffset()):null;
     if(story!=null) {
       int b=f.getMarkStartOffset(),e=f.getMarkEndOffset(),q=f.hasSeparator()?f.getMarkSeparatorOffset():e;
       if(story.charAt(b)!=19||story.charAt(e)!=21||(f.hasSeparator()&&story.charAt(q)!=20))throw new IllegalArgumentException("POI marker mismatch "+p+" "+b);
       row.put("instruction",story.substring(b+1,q));row.put("cached_display",f.hasSeparator()?story.substring(q+1,e):null);
     }
     rows.add(row);
    }
   }
   result.put(Path.of(path).getFileName().toString(),rows);
  }catch(Exception e){result.put(Path.of(path).getFileName().toString(),Map.of("hold",e.toString()));}
  System.out.println(new ObjectMapper().writerWithDefaultPrettyPrinter().writeValueAsString(result));
 }
}
