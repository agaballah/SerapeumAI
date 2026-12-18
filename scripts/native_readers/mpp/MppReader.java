import java.nio.file.*;
import org.mpxj.ProjectFile;
import org.mpxj.reader.UniversalProjectReader;
import org.mpxj.mspdi.MSPDIWriter;

/** Read only local MPP, emit an open derivative. No schedule/recalculation call. */
public class MppReader {
    public static void main(String[] args) throws Exception {
        if (args.length != 2) throw new IllegalArgumentException("source.mpp output.xml");
        Path src=Path.of(args[0]), out=Path.of(args[1]);
        if (!src.getFileName().toString().toLowerCase().endsWith(".mpp") ||
            !out.getFileName().toString().toLowerCase().endsWith(".xml") ||
            Files.exists(out) || Files.size(src)>64L*1024*1024)
            throw new IllegalArgumentException("Unsupported MPP input or output");
        ProjectFile project=new UniversalProjectReader().read(src.toString());
        if (project==null) throw new IllegalArgumentException("No schedule decoded");
        MSPDIWriter writer=new MSPDIWriter();
        writer.setMicrosoftProjectCompatibleOutput(false);
        writer.write(project,out.toString());
    }
}
