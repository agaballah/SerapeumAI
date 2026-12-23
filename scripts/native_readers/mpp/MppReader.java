import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.mpxj.Duration;
import org.mpxj.Task;
import org.mpxj.TaskField;
import org.mpxj.ProjectFile;
import org.mpxj.reader.UniversalProjectReader;
import org.mpxj.mspdi.MSPDIWriter;

/** Read only local MPP, emit an open derivative. No schedule/recalculation call. */
public class MppReader {
    // A cached MPXJ value is a reader observation, not necessarily a
    // directly stored native field. Do not invoke lazy calculated getters.
    static Object cached(Task task, TaskField field) {
        Object value=task.getCachedValue(field);
        if(value==null) return null;
        if(value instanceof Duration) {
            Duration d=(Duration)value;
            return Map.of("value",d.getDuration(),"units",d.getUnits().name());
        }
        if(value instanceof Boolean || value instanceof Number || value instanceof String) return value;
        throw new IllegalArgumentException("Unexpected cached field type: "+field);
    }

    static void cacheObservations(ProjectFile project, Path src, Path output) throws Exception {
        List<Map<String,Object>> rows=new ArrayList<>();
        Map<String,TaskField> fields=new LinkedHashMap<>();
        fields.put("duration",TaskField.DURATION);
        fields.put("scheduled_duration",TaskField.SCHEDULED_DURATION);
        fields.put("estimated",TaskField.ESTIMATED);
        fields.put("total_slack",TaskField.TOTAL_SLACK);
        fields.put("free_slack",TaskField.FREE_SLACK);
        fields.put("start_slack",TaskField.START_SLACK);
        fields.put("finish_slack",TaskField.FINISH_SLACK);
        for(Task task:project.getTasks()) {
            if(task==null || task.getUniqueID()==null)continue;
            Map<String,Object> row=new LinkedHashMap<>();
            row.put("uid",String.valueOf(task.getUniqueID()));
            for(Map.Entry<String,TaskField> field:fields.entrySet())
                row.put(field.getKey(),cached(task,field.getValue()));
            rows.add(row);
            if(rows.size()>100000)throw new IllegalArgumentException("Cached-field budget exceeded");
        }
        Map<String,Object> receipt=new LinkedHashMap<>();
        receipt.put("schema",1);
        receipt.put("source_sha256",HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(src))));
        receipt.put("status","MPXJ_CACHED_READER_OBSERVATIONS_NOT_NATIVE_CERTIFIED");
        receipt.put("minutes_per_day",project.getProjectProperties().getMinutesPerDay());
        receipt.put("minutes_per_week",project.getProjectProperties().getMinutesPerWeek());
        receipt.put("tasks",rows);
        byte[] encoded=new ObjectMapper().writeValueAsBytes(receipt);
        if(encoded.length>64L*1024*1024)throw new IllegalArgumentException("Cached-field byte budget exceeded");
        Files.write(output,encoded,StandardOpenOption.CREATE_NEW);
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2) throw new IllegalArgumentException("source.mpp output.xml");
        Path src=Path.of(args[0]), out=Path.of(args[1]);
        if (!src.getFileName().toString().toLowerCase().endsWith(".mpp") ||
            !out.getFileName().toString().toLowerCase().endsWith(".xml") ||
            Files.exists(out) || Files.size(src)>64L*1024*1024)
            throw new IllegalArgumentException("Unsupported MPP input or output");
        ProjectFile project=new UniversalProjectReader().read(src.toString());
        if (project==null) throw new IllegalArgumentException("No schedule decoded");
        cacheObservations(project,src,out.resolveSibling("schedule.cached.json"));
        MSPDIWriter writer=new MSPDIWriter();
        writer.setMicrosoftProjectCompatibleOutput(false);
        writer.write(project,out.toString());
    }
}
