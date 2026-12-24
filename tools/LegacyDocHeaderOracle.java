import java.io.FileInputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import org.apache.poi.hwpf.HWPFDocument;
import org.apache.poi.hwpf.extractor.WordExtractor;

/** Independent development oracle. Apache POI decodes original live text;
 *  the source PLC supplies logical story boundaries, not printed pages. */
public class LegacyDocHeaderOracle {
 static void emit(String kind,int index,int a,int b,String value) {
  System.out.println(kind+"\t"+index+"\t"+a+"\t"+b+"\t"+Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8)));
 }
 public static void main(String[] args) throws Exception {
  try(var in=new FileInputStream(args[0]);var doc=new HWPFDocument(in);var ex=new WordExtractor(doc)) {
   int i=0;
   for(String s:ex.getParagraphText()) if(!s.isBlank()) emit("body",++i,0,0,s);
   var fib=doc.getFileInformationBlock();
   String story=doc.getHeaderStoryRange().text();
   int size=fib.getPlcfHddSize();
   if(size==0)return;
   ByteBuffer b=ByteBuffer.wrap(doc.getTableStream(),fib.getPlcfHddOffset(),size).order(ByteOrder.LITTLE_ENDIAN);
   int start=b.getInt();
   for(i=0;i<size/4-2;i++){
    int end=b.getInt();
    if(start<0||end<start||end>story.length())throw new IllegalStateException("POI story range unavailable");
    emit("header_story",i,start,end,story.substring(start,end));
    start=end;
   }
  }
 }
}
