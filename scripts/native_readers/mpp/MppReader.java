import java.nio.file.*;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import org.apache.poi.poifs.filesystem.*;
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

    // Source-located, reviewed native stream fields. The task map itself
    // declares offsets and IDs; no hard-coded data offsets or CPM calculations.
    static int u16(byte[] b,int o) { return Short.toUnsignedInt(ByteBuffer.wrap(b,o,2).order(ByteOrder.LITTLE_ENDIAN).getShort()); }
    static int i32(byte[] b,int o) { return ByteBuffer.wrap(b,o,4).order(ByteOrder.LITTLE_ENDIAN).getInt(); }
    static String sha(byte[] b) throws Exception { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b)); }
    static byte[] stream(DirectoryEntry d,String n) throws Exception {
        DocumentEntry e=(DocumentEntry)d.getEntry(n);
        if(e.getSize()<0 || e.getSize()>64*1024*1024) throw new IllegalArgumentException("Native stream budget");
        try(DocumentInputStream in=new DocumentInputStream(e)) {
            byte[] b=in.readAllBytes();
            if(b.length!=e.getSize()) throw new IllegalArgumentException("Native stream size mismatch");
            return b;
        }
    }
    static Map<String,Object> declared(byte[] m,int at,int block) {
        return Map.of("map_offset",at,"field_id",i32(m,at+12),"data_offset",u16(m,at+4),
            "category",u16(m,at+20),"size_bytes",u16(m,at+22),"block",block,
            "map_record_hex",HexFormat.of().formatHex(m,at,at+28));
    }
    static final Set<Integer> TARGET_FIELDS=Set.of(17,18,21,22,23,25,28,29,31,32,33,35,36,37,38,39,40,41,42,86,93,99,100,152,181,249,401,437,438,439,1289);
    static Map<Integer,Map<String,Object>> fieldMap(byte[] m) {
        if(m.length%28!=0) throw new IllegalArgumentException("Malformed native field map");
        Map<Integer,Map<String,Object>> rows=new HashMap<>();
        int last=0,block=0;
        for(int i=0;i<m.length;i+=28) {
            int off=u16(m,i+4), category=u16(m,i+20), field=i32(m,i+12);
            if(category!=0x0b && category!=0x64 && off!=65535) {if(off<last)block++;last=off;}
            if(field>=188743680 && field<188743680+65536 && TARGET_FIELDS.contains(field-188743680)) {
                if(rows.put(field-188743680,declared(m,i,block))!=null) throw new IllegalArgumentException("Duplicate target map field");
            }
        }
        return rows;
    }
    static boolean fixed(Map<String,Object> f,int size) { return fixed(f,size,size==2?2:3); }
    static boolean fixed(Map<String,Object> f,int size,int category) {
        return f!=null && (int)f.get("block")==0 && (int)f.get("size_bytes")==size &&
            (int)f.get("data_offset")!=65535 && (int)f.get("category")==category;
    }
    static Map<String,Object> observation(byte[] b,int start,int end,Map<String,Object> f,String path,int size) {
        return observation(b,start,end,f,path,size,size==2?2:3);
    }
    static Map<String,Object> observation(byte[] b,int start,int end,Map<String,Object> f,String path,int size,int category) {
        if(!fixed(f,size,category)) return null;
        int off=start+(int)f.get("data_offset");
        if(off<start || off+size>end) return null;
        return Map.of("stream",path,"offset",off,"size_bytes",size,"value",size==2?u16(b,off):i32(b,off),
            "bytes_hex",HexFormat.of().formatHex(b,off,off+size),"field_map",f);
    }
    static Map<String,Object> nativeFixedFields(ProjectFile project,Path src) throws Exception {
        try(POIFSFileSystem fs=new POIFSFileSystem(src.toFile(),true)) {
            DirectoryEntry root=fs.getRoot();
            List<String> projectDirs=new ArrayList<>();
            for(String name:List.of("   114","   112","   19"))if(root.hasEntry(name))projectDirs.add(name);
            String projectDir=projectDirs.size()==1?projectDirs.get(0):null;
            if(projectDir==null) throw new IllegalArgumentException("Native fixed field layout not qualified for this MPP release");
            DirectoryEntry pd=(DirectoryEntry)root.getEntry(projectDir);
            byte[] props=stream(pd,"Props");
            if(props.length<16)throw new IllegalArgumentException("Native Props header");
            int count=u16(props,12),at=16;
            Map<Integer,byte[]> maps=new HashMap<>();
            Map<Integer,Integer> mapOffsets=new HashMap<>();
            for(int i=0;i<count;i++) {
                if(at+12>props.length)throw new IllegalArgumentException("Native Props entry header");
                int size=i32(props,at),key=i32(props,at+4);at+=12;
                if(size<=0 || size>props.length-at)throw new IllegalArgumentException("Native Props entry size");
                if(key==131092 || key==50331668) {
                    if(maps.put(key,Arrays.copyOfRange(props,at,at+size))!=null)throw new IllegalArgumentException("Duplicate native field map");
                    mapOffsets.put(key,at);
                }
                at+=size+(size&1);
            }
            if(!maps.containsKey(131092))throw new IllegalArgumentException("No explicit primary task field map");
            Map<Integer,Map<String,Object>> map=fieldMap(maps.get(131092));
            Map<Integer,Map<String,Object>> second=maps.containsKey(50331668)?fieldMap(maps.get(50331668)):Map.of();
            Set<Integer> conflictingExtended=new HashSet<>();
            for(int k:TARGET_FIELDS) {
                Map<String,Object> a=map.get(k),b=second.get(k);
                // Field locations must agree wherever both maps declare the same fixed field.
                if(a!=null && b!=null)for(String name:List.of("data_offset","category","size_bytes","block"))
                    if(!a.get(name).equals(b.get(name))) {
                        if(Set.of(21,22,23,86,29,152,181,438,439).contains(k))throw new IllegalArgumentException("Conflicting native task field maps");
                        conflictingExtended.add(k);
                    }
            }
            if(!fixed(map.get(86),4)||!fixed(map.get(23),4))throw new IllegalArgumentException("Native task identity mapping absent");
            DirectoryEntry td=(DirectoryEntry)pd.getEntry("TBkndTask");
            byte[] meta=stream(td,"FixedMeta"),data=stream(td,"FixedData");
            String streamPath=projectDir+"/TBkndTask/FixedData";
            if(meta.length<16 || i32(meta,0)!=0xFADFADBA || (meta.length-16)%47!=0 ||
                i32(meta,8)!=(meta.length-16)/47)throw new IllegalArgumentException("Native fixed meta layout unqualified");
            int n=(meta.length-16)/47;
            if(n>100003)throw new IllegalArgumentException("Native task row budget");
            Map<Integer,Integer> ids=new HashMap<>();
            for(Task t:project.getTasks())if(t!=null && t.getUniqueID()!=null && t.getID()!=null) {
                if(ids.put(t.getUniqueID(),t.getID())!=null)throw new IllegalArgumentException("Ambiguous task identity");
            }
            Map<Integer,List<Map<String,Object>>> candidates=new HashMap<>();
            Set<Integer> deleted=new HashSet<>();
            for(int i=3;i<n;i++) {
                int pos=16+i*47,start=i32(meta,pos+4),end=i+1<n?i32(meta,pos+47+4):data.length;
                if(start<0 || end<=start || end>data.length)continue;
                int uidOffset=(int)map.get(86).get("data_offset"),idOffset=(int)map.get(23).get("data_offset");
                if((i32(meta,pos)&2)!=0) {
                    // A deleted block may contain only a short UID; protect any
                    // corresponding accepted task against ambiguous source identity.
                    if(start+uidOffset+2<=end)deleted.add(u16(data,start+uidOffset));
                    continue;
                }
                if(start+Math.max(uidOffset,idOffset)+4>end)continue;
                int uid=i32(data,start+uidOffset),id=i32(data,start+idOffset);
                if(!Objects.equals(ids.get(uid),id))continue;
                Map<String,Object> row=new LinkedHashMap<>();
                row.put("uid",String.valueOf(uid));row.put("id",id);
                row.put("fixed_meta_offset",pos);row.put("fixed_data_start",start);row.put("fixed_data_end",end);
                row.put("native_uid",observation(data,start,end,map.get(86),streamPath,4));
                row.put("native_id",observation(data,start,end,map.get(23),streamPath,4));
                Map<String,Object> fields=new LinkedHashMap<>();
                fields.put("free_slack",observation(data,start,end,map.get(21),streamPath,4));
                fields.put("start_slack",observation(data,start,end,map.get(438),streamPath,4));
                fields.put("finish_slack",observation(data,start,end,map.get(439),streamPath,4));
                fields.put("total_slack",observation(data,start,end,map.get(22),streamPath,4));
                fields.put("scheduled_duration",observation(data,start,end,map.get(29),streamPath,4));
                fields.put("actual_duration_units_code",observation(data,start,end,map.get(181),streamPath,2));
                fields.put("duration_units_code",observation(data,start,end,map.get(152),streamPath,2));
                Map<String,int[]> extended=new LinkedHashMap<>();
                extended.put("constraint_type_code",new int[]{17,2,2});
                extended.put("constraint_date",new int[]{18,4,19});
                extended.put("priority",new int[]{25,2,2});
                extended.put("actual_duration",new int[]{28,4,3});
                extended.put("remaining_duration",new int[]{31,4,3});
                extended.put("percent_complete",new int[]{32,2,2});
                extended.put("percent_work_complete",new int[]{33,2,2});
                extended.put("scheduled_start",new int[]{35,4,19});
                extended.put("scheduled_finish",new int[]{36,4,19});
                extended.put("early_start",new int[]{37,4,19});
                extended.put("early_finish",new int[]{38,4,19});
                extended.put("late_start",new int[]{39,4,19});
                extended.put("late_finish",new int[]{40,4,19});
                extended.put("actual_start",new int[]{41,4,19});
                extended.put("actual_finish",new int[]{42,4,19});
                extended.put("created_date",new int[]{93,4,19});
                extended.put("resume_date",new int[]{99,4,19});
                extended.put("stop_date",new int[]{100,4,19});
                extended.put("outline_level",new int[]{249,2,2});
                extended.put("calendar_uid",new int[]{401,4,3});
                extended.put("deadline",new int[]{437,4,19});
                for(var entry:extended.entrySet()) {
                    int[] spec=entry.getValue();
                    fields.put(entry.getKey(),conflictingExtended.contains(spec[0])?null:observation(data,start,end,map.get(spec[0]),streamPath,spec[1],spec[2]));
                }
                row.put("fields",fields);candidates.computeIfAbsent(uid,k->new ArrayList<>()).add(row);
            }
            List<Map<String,Object>> tasks=new ArrayList<>();
            List<String> held=new ArrayList<>();
            for(int uid:new TreeSet<>(ids.keySet())) {
                List<Map<String,Object>> rows=candidates.getOrDefault(uid,List.of());
                if(rows.size()!=1 || deleted.contains(uid))held.add(String.valueOf(uid));else tasks.add(rows.get(0));
            }
            Map<String,Object> receipt=new LinkedHashMap<>();
            receipt.put("status","MPP_NATIVE_FIXED_SOURCE_REVIEW_ONLY");
            receipt.put("project_storage",projectDir);receipt.put("props_sha256",sha(props));
            receipt.put("fixed_meta_sha256",sha(meta));receipt.put("fixed_data_sha256",sha(data));
            receipt.put("field_map_sha256",sha(maps.get(131092)));receipt.put("field_map_props_offset",mapOffsets.get(131092));
            receipt.put("secondary_field_map_sha256",maps.containsKey(50331668)?sha(maps.get(50331668)):null);
            receipt.put("total_slack_map_status",map.containsKey(22)||second.containsKey(22)?"FIELD_DECLARED_REVIEW_ONLY":"NOT_DECLARED_IN_CAPTURED_TASK_MAPS");
            receipt.put("field_contract",2);receipt.put("conflicting_extended_field_ids",new TreeSet<>(conflictingExtended));
            receipt.put("held_uids",held);receipt.put("tasks",tasks);return receipt;
        }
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
        try { receipt.put("native_fixed",nativeFixedFields(project,src)); }
        catch(Exception ex) { receipt.put("native_fixed_hold",ex.getClass().getSimpleName()+": "+ex.getMessage()); }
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
