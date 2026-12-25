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
    static final Set<Integer> TARGET_FIELDS=Set.of(17,18,21,22,23,25,28,29,31,32,33,35,36,37,38,39,40,41,42,86,93,99,100,152,181,249,401,437,438,439,1283,1284,1285,1286,1287,1288,1289);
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
            receipt.put("held_uids",held);receipt.put("tasks",tasks);
            if(projectDir.equals("   114")) {
                try {receipt.put("manual_lane",nativeManualFields(root,td,projectDir,map,conflictingExtended,meta,tasks));}
                catch(Exception ex) {receipt.put("manual_lane_hold",ex.getClass().getSimpleName()+": "+ex.getMessage());}
            }
            return receipt;
        }
    }

    // The MPP14 native second block shares the primary FixedMeta row index.
    // Version-specific flag masks come from the pinned MPP14Reader source;
    // CompObj's stored application name selects the measured layout.
    static Map<String,Object> secondaryObservation(byte[] data,int start,int end,Map<String,Object> f,String path,int size,int category) {
        if(f==null || (int)f.get("block")!=1 || (int)f.get("size_bytes")!=size || (int)f.get("category")!=category || (int)f.get("data_offset")==65535)return null;
        int loc=start+(int)f.get("data_offset");
        if(loc<start || loc+size>end)return null;
        return Map.of("stream",path,"offset",loc,"size_bytes",size,"value",size==2?u16(data,loc):i32(data,loc),
            "bytes_hex",HexFormat.of().formatHex(data,loc,loc+size),"field_map",f);
    }
    static Map<String,Object> sourceFlag(byte[] m,int start,int rel,int mask,String path) {
        int b=Byte.toUnsignedInt(m[start+rel]);
        return Map.of("stream",path,"offset",start+rel,"mask",mask,"byte_value",b,"bytes_hex",HexFormat.of().formatHex(m,start+rel,start+rel+1),"value",(b&mask)!=0);
    }
    static Map<String,Object> nativeManualFields(DirectoryEntry root,DirectoryEntry td,String projectDir,
            Map<Integer,Map<String,Object>> map,Set<Integer> conflicts,byte[] primaryMeta,List<Map<String,Object>> primaryRows) throws Exception {
        byte[] comp=stream(root,"\u0001CompObj");
        if(comp.length<33)throw new IllegalArgumentException("CompObj version header absent");
        int len=i32(comp,28);
        if(len<2 || len>128 || 32+len>comp.length || comp[32+len-1]!=0)throw new IllegalArgumentException("CompObj version bounds");
        String app=new String(comp,32,len-1,java.nio.charset.StandardCharsets.US_ASCII);
        java.util.regex.Matcher v=java.util.regex.Pattern.compile("Microsoft[. ]Project[. ](14|15|16)\\.0").matcher(app);
        if(!v.matches())throw new IllegalArgumentException("Native manual application version unqualified");
        int version=Integer.parseInt(v.group(1));
        byte[] meta=stream(td,"Fixed2Meta"),data=stream(td,"Fixed2Data");
        int count=i32(primaryMeta,8);
        if(count<=0 || meta.length<16 || i32(meta,0)!=0xFADFADBA || i32(meta,8)!=count || (meta.length-16)%count!=0)
            throw new IllegalArgumentException("Fixed2Meta primary index parity unavailable");
        int width=(meta.length-16)/count;
        if(width<92 || width>96)throw new IllegalArgumentException("Fixed2Meta width unqualified");
        int[] offsets=new int[count+1]; offsets[count]=data.length;
        for(int i=0;i<count;i++)offsets[i]=i32(meta,16+i*width+4);
        if(offsets[0]!=0)throw new IllegalArgumentException("Fixed2Data initial offset mismatch");
        for(int i=0;i<count;i++)if(offsets[i]<0 || offsets[i+1]<=offsets[i] || offsets[i+1]>data.length)
            throw new IllegalArgumentException("Fixed2Data row offsets ambiguous");
        byte[] vm=stream(td,"VarMeta"),vd=stream(td,"Var2Data");
        if(vm.length<24 || i32(vm,0)!=0xFADFADBA || i32(vm,8)<0 || i32(vm,8)>1000000 || 24L+12L*i32(vm,8)!=vm.length || i32(vm,20)!=vd.length)
            throw new IllegalArgumentException("Native variable metadata layout unqualified");
        Map<Integer,Map<Integer,Integer>> textEntries=new HashMap<>();
        Set<String> duplicateText=new HashSet<>();
        for(int j=24;j<vm.length;j+=12) {
            int uid=i32(vm,j),type=u16(vm,j+8);
            if(type>=1285&&type<=1287) {
                Map<Integer,Integer> byType=textEntries.computeIfAbsent(uid,k->new HashMap<>());
                if(byType.put(type,j)!=null)duplicateText.add(uid+":"+type);
            }
        }
        String base=projectDir+"/TBkndTask/",metaPath=base+"Fixed2Meta",dataPath=base+"Fixed2Data";
        List<Map<String,Object>> rows=new ArrayList<>();List<String> held=new ArrayList<>();
        for(Map<String,Object> source:primaryRows) {
            String uid=(String)source.get("uid");int pp=(int)source.get("fixed_meta_offset");
            if(pp<16 || (pp-16)%47!=0 || (pp-16)/47>=count) {held.add(uid);continue;}
            int index=(pp-16)/47,mp=16+index*width,st=offsets[index],en=offsets[index+1];
            Map<String,Object> row=new LinkedHashMap<>();
            row.put("uid",uid);row.put("id",source.get("id"));row.put("primary_fixed_meta_offset",pp);
            row.put("fixed2_meta_offset",mp);row.put("fixed2_meta_row_hex",HexFormat.of().formatHex(meta,mp,mp+width));
            row.put("fixed2_data_start",st);row.put("fixed2_data_end",en);
            Map<String,Object> fields=new LinkedHashMap<>();
            fields.put("displayed_start",conflicts.contains(1283)?null:secondaryObservation(data,st,en,map.get(1283),dataPath,4,19));
            fields.put("displayed_finish",conflicts.contains(1284)?null:secondaryObservation(data,st,en,map.get(1284),dataPath,4,19));
            fields.put("manual_duration",conflicts.contains(1288)?null:secondaryObservation(data,st,en,map.get(1288),dataPath,4,3));
            fields.put("manual_duration_units_code",conflicts.contains(1289)?null:secondaryObservation(data,st,en,map.get(1289),dataPath,2,2));
            row.put("fields",fields);
            int startTextOff=version==14?86:87,finishTextOff=startTextOff,durationTextOff=version==16?88:startTextOff;
            int startTextMask=version==14?4:version==15?2:64,finishTextMask=version==14?8:version==15?4:128,durationTextMask=version==14?16:version==15?8:1;
            row.put("flags",Map.of("manual",sourceFlag(meta,mp,8,version==14?8:128,metaPath),
                "active",sourceFlag(meta,mp,8,version==14?4:64,metaPath),
                "show_start_text",sourceFlag(meta,mp,startTextOff,startTextMask,metaPath),
                "show_finish_text",sourceFlag(meta,mp,finishTextOff,finishTextMask,metaPath),
                "show_duration_text",sourceFlag(meta,mp,durationTextOff,durationTextMask,metaPath)));
            Map<String,Object> texts=new LinkedHashMap<>();
            for(int type=1285;type<=1287;type++) {
                String name=type==1285?"start_text":type==1286?"finish_text":"duration_text";
                Map<String,Object> fm=map.get(type);Integer j=textEntries.getOrDefault(Integer.parseInt(uid),Map.of()).get(type);
                if(conflicts.contains(type) || fm==null || (int)fm.get("data_offset")!=65535 || (int)fm.get("category")!=8 || j==null || duplicateText.contains(uid+":"+type)) {texts.put(name,null);continue;}
                int at=i32(vm,j+4);
                if(at<0 || at>vd.length-4) {texts.put(name,null);continue;}
                int size=i32(vd,at);
                if(size<0 || size>65536 || (size&1)!=0 || size>vd.length-at-4) {texts.put(name,null);continue;}
                texts.put(name,Map.of("stream",base+"Var2Data","offset",at,"size_bytes",size,"record_hex",HexFormat.of().formatHex(vd,at,at+4+size),
                    "var_meta_offset",j,"var_meta_record_hex",HexFormat.of().formatHex(vm,j,j+12),"field_map",fm));
            }
            row.put("texts",texts);rows.add(row);
        }
        Map<String,Object> out=new LinkedHashMap<>();
        out.put("status","MPP_NATIVE_MANUAL_SOURCE_REVIEW_ONLY");out.put("application_version",version);
        out.put("compobj_sha256",sha(comp));out.put("compobj_offset",28);out.put("compobj_version_record_hex",HexFormat.of().formatHex(comp,28,32+len));
        out.put("fixed2_meta_sha256",sha(meta));out.put("fixed2_data_sha256",sha(data));out.put("var_meta_sha256",sha(vm));out.put("var_data_sha256",sha(vd));
        out.put("fixed2_meta_width",width);out.put("primary_row_count",count);out.put("held_uids",held);out.put("tasks",rows);return out;
    }

    // Native assignment fixed records, independently bounded inside the existing isolated reader.
    // The MSPDI writer may omit zero-valued fields or emit synthetic assignments.
    static final Map<String,int[]> ASSIGNMENT_FIELDS=Map.ofEntries(
        Map.entry("uid",new int[]{0,4,3}),Map.entry("task_uid",new int[]{1,4,3}),
        Map.entry("resource_uid",new int[]{2,4,3}),Map.entry("units",new int[]{7,8,102}),
        Map.entry("work",new int[]{8,8,101}),Map.entry("actual_work",new int[]{10,8,101}),
        Map.entry("regular_work",new int[]{11,8,101}),Map.entry("remaining_work",new int[]{12,8,101}),
        Map.entry("start",new int[]{20,4,19}),Map.entry("finish",new int[]{21,4,19}),
        Map.entry("cost",new int[]{26,8,101}),Map.entry("actual_cost",new int[]{28,8,101}),
        Map.entry("remaining_cost",new int[]{29,8,101}));
    static Map<Integer,Map<String,Object>> sourceFixedMap(byte[] m,int fieldBase,Map<String,int[]> specifications) {
        if(m.length%28!=0)throw new IllegalArgumentException("Malformed source fixed field map");
        Map<Integer,Map<String,Object>> result=new HashMap<>();int prior=0,block=0;
        Set<Integer> ids=new HashSet<>();for(int[] v:specifications.values())ids.add(v[0]);
        for(int i=0;i<m.length;i+=28) {
            int off=u16(m,i+4),cat=u16(m,i+20),id=i32(m,i+12)-fieldBase;
            if(cat!=11 && cat!=100 && off!=65535) {if(off<prior)block++;prior=off;}
            if(ids.contains(id)&&result.put(id,declared(m,i,block))!=null)throw new IllegalArgumentException("Duplicate source fixed map field");
        }
        return result;
    }
    static Map<String,Object> nativeAssignments(Path src) throws Exception {
        try(POIFSFileSystem fs=new POIFSFileSystem(src.toFile(),true)) {
            DirectoryEntry root=fs.getRoot();if(!root.hasEntry("   114"))throw new IllegalArgumentException("MPP14 assignment layout required");
            DirectoryEntry pd=(DirectoryEntry)root.getEntry("   114");
            byte[] props=stream(pd,"Props");if(props.length<16)throw new IllegalArgumentException("Props header");
            Map<Integer,byte[]> maps=new HashMap<>();Map<Integer,Integer> offsets=new HashMap<>();
            int at=16;
            for(int i=0;i<u16(props,12);i++) {
                if(at+12>props.length)throw new IllegalArgumentException("Props bounds");
                int size=i32(props,at),key=i32(props,at+4);at+=12;
                if(size<=0 || size>props.length-at)throw new IllegalArgumentException("Props size");
                if(key==131095 || key==50331671) {
                    if(maps.put(key,Arrays.copyOfRange(props,at,at+size))!=null)throw new IllegalArgumentException("Duplicate assignment map");
                    offsets.put(key,at);
                }
                at+=size+(size&1);
            }
            if(maps.size()!=2)throw new IllegalArgumentException("Both explicit assignment maps required");
            var map=sourceFixedMap(maps.get(131095),255852544,ASSIGNMENT_FIELDS);var secondary=sourceFixedMap(maps.get(50331671),255852544,ASSIGNMENT_FIELDS);
            for(int[] v:ASSIGNMENT_FIELDS.values()) {
                var a=map.get(v[0]);var b=secondary.get(v[0]);
                if(!fixed(a,v[1],v[2])||!fixed(b,v[1],v[2])||!a.get("data_offset").equals(b.get("data_offset")))
                    throw new IllegalArgumentException("Assignment field map unresolved: "+v[0]);
            }
            DirectoryEntry ad=(DirectoryEntry)pd.getEntry("TBkndAssn");
            byte[] meta=stream(ad,"FixedMeta"),data=stream(ad,"FixedData"),vm=stream(ad,"VarMeta");
            if(meta.length<16||i32(meta,0)!=0xFADFADBA||(meta.length-16)%34!=0||i32(meta,8)!=(meta.length-16)/34||
                data.length%110!=0||data.length/110>100000||data.length/110<(meta.length-16)/34||vm.length<24||i32(vm,0)!=0xFADFADBA||
                (vm.length-24)%12!=0||i32(vm,8)!=(vm.length-24)/12)throw new IllegalArgumentException("Assignment stream layout unresolved");
            int count=(meta.length-16)/34;if(count>100000)throw new IllegalArgumentException("Assignment budget");
            Map<Integer,Integer> var=new HashMap<>();
            for(int i=24;i<vm.length;i+=12)var.putIfAbsent(i32(vm,i),i);
            List<Map<String,Object>> rows=new ArrayList<>();Set<Integer> seen=new HashSet<>(),positions=new HashSet<>();
            int inactive=0,held=0;
            List<Integer> metadataDataOffsets=new ArrayList<>();
            for(int i=0;i<count;i++) {
                int mp=16+i*34,st=i32(meta,mp+4);
                if(st<0||st%110!=0||st>data.length-110||!positions.add(st))throw new IllegalArgumentException("Assignment row offsets");
                metadataDataOffsets.add(st);
                if(meta[mp]!=0){inactive++;continue;}
                Map<String,Object> fields=new LinkedHashMap<>();
                for(var entry:ASSIGNMENT_FIELDS.entrySet()) {
                    int[] v=entry.getValue();var f=map.get(v[0]);int pos=st+(int)f.get("data_offset");
                    if(pos<st||pos+v[1]>st+110)throw new IllegalArgumentException("Assignment field outside record");
                    fields.put(entry.getKey(),Map.of("offset",pos,"bytes_hex",HexFormat.of().formatHex(data,pos,pos+v[1]),
                        "field_map",f,"secondary_field_map",secondary.get(v[0])));
                }
                int uid=i32(data,st+(int)map.get(0).get("data_offset"));
                if(!var.containsKey(uid)){held++;continue;}
                if(!seen.add(uid))throw new IllegalArgumentException("Duplicate active assignment identity");
                int vp=var.get(uid);
                rows.add(Map.of("uid",String.valueOf(uid),"fixed_meta_offset",mp,"fixed_meta_hex",HexFormat.of().formatHex(meta,mp,mp+34),
                    "fixed_data_start",st,"var_meta_offset",vp,"var_meta_hex",HexFormat.of().formatHex(vm,vp,vp+12),"fields",fields));
            }
            Map<String,Object> result=new LinkedHashMap<>();
            result.put("status","MPP14_NATIVE_ASSIGNMENTS_REVIEW_ONLY");result.put("project_storage","   114");
            result.put("props_sha256",sha(props));result.put("fixed_meta_sha256",sha(meta));result.put("fixed_data_sha256",sha(data));result.put("var_meta_sha256",sha(vm));
            result.put("map_sha256",sha(maps.get(131095)));result.put("secondary_map_sha256",sha(maps.get(50331671)));
            result.put("map_props_offset",offsets.get(131095));result.put("secondary_map_props_offset",offsets.get(50331671));
            result.put("row_count",count);result.put("inactive_count",inactive);result.put("held_count",held);result.put("assignments",rows);
            // Some saves retain spare/unreferenced fixed slots. Metadata, not
            // fixed-data length, defines the qualified active assignments.
            List<Map<String,Object>> unreferenced=new ArrayList<>();
            for(int st=0;st<data.length;st+=110)if(!positions.contains(st))
                unreferenced.add(Map.of("offset",st,"bytes_hex",HexFormat.of().formatHex(data,st,st+110)));
            result.put("data_slot_count",data.length/110);
            result.put("metadata_data_offsets",metadataDataOffsets);
            result.put("unreferenced_data_slots",unreferenced);
            return result;
        }
    }

    // The source resource-to-calendar link is a real MPP calendar record, even
    // when Microsoft Project omits the unnamed resource calendar in MSPDI.
    static final Map<String,int[]> RESOURCE_FIELDS=Map.ofEntries(
        Map.entry("id",new int[]{0,4,3}),Map.entry("uid",new int[]{27,4,3}),
        Map.entry("max_units",new int[]{4,8,102}),Map.entry("standard_rate_raw",new int[]{6,8,5}),
        Map.entry("overtime_rate_raw",new int[]{7,8,5}),Map.entry("cost_per_use_raw",new int[]{18,8,101}),
        Map.entry("actual_cost_raw",new int[]{11,8,101}),Map.entry("cost_raw",new int[]{12,8,101}),
        Map.entry("remaining_cost_raw",new int[]{21,8,101}),Map.entry("work",new int[]{13,8,101}),
        Map.entry("actual_work",new int[]{14,8,101}),Map.entry("remaining_work",new int[]{22,8,101}),
        Map.entry("regular_work",new int[]{38,8,101}),Map.entry("accrue_code",new int[]{19,2,2}),
        Map.entry("standard_rate_format_code",new int[]{70,2,2}),Map.entry("overtime_rate_format_code",new int[]{71,2,2}));
    static Map<String,Object> nativeResourceCalendar(Path src) throws Exception {
        try(POIFSFileSystem fs=new POIFSFileSystem(src.toFile(),true)) {
            DirectoryEntry root=fs.getRoot();
            if(!root.hasEntry("   114"))throw new IllegalArgumentException("MPP14 resource/calendar layout required");
            byte[] comp=stream(root,"\u0001CompObj");
            if(comp.length<33)throw new IllegalArgumentException("CompObj header");
            int len=i32(comp,28);
            if(len<2||len>128||32+len>comp.length||comp[32+len-1]!=0)throw new IllegalArgumentException("CompObj bounds");
            String app=new String(comp,32,len-1,java.nio.charset.StandardCharsets.US_ASCII);
            if(!app.matches("Microsoft[. ]Project[. ](14|15|16)\\.0"))throw new IllegalArgumentException("Resource calendar source version unqualified");
            DirectoryEntry pd=(DirectoryEntry)root.getEntry("   114");
            byte[] props=stream(pd,"Props");if(props.length<16)throw new IllegalArgumentException("Props header");
            Map<Integer,byte[]> maps=new HashMap<>();Map<Integer,Integer> offsets=new HashMap<>();
            int at=16;
            for(int i=0;i<u16(props,12);i++) {
                if(at+12>props.length)throw new IllegalArgumentException("Props bounds");
                int size=i32(props,at),key=i32(props,at+4);at+=12;
                if(size<=0||size>props.length-at)throw new IllegalArgumentException("Props size");
                if(key==131093||key==50331669) {
                    if(maps.put(key,Arrays.copyOfRange(props,at,at+size))!=null)throw new IllegalArgumentException("Duplicate resource map");
                    offsets.put(key,at);
                }
                at+=size+(size&1);
            }
            if(maps.size()!=2)throw new IllegalArgumentException("Both resource maps required");
            var map=sourceFixedMap(maps.get(131093),205520896,RESOURCE_FIELDS);
            var secondary=sourceFixedMap(maps.get(50331669),205520896,RESOURCE_FIELDS);
            for(int[] v:RESOURCE_FIELDS.values()) {
                var a=map.get(v[0]);var b=secondary.get(v[0]);
                if(!fixed(a,v[1],v[2])||!fixed(b,v[1],v[2])||!a.get("data_offset").equals(b.get("data_offset")))
                    throw new IllegalArgumentException("Resource field map unresolved: "+v[0]);
            }
            DirectoryEntry rd=(DirectoryEntry)pd.getEntry("TBkndRsc");
            byte[] meta=stream(rd,"FixedMeta"),data=stream(rd,"FixedData"),vm=stream(rd,"VarMeta");
            if(meta.length<16||i32(meta,0)!=0xFADFADBA||(meta.length-16)%37!=0||i32(meta,8)!=(meta.length-16)/37||
                vm.length<24||i32(vm,0)!=0xFADFADBA||(vm.length-24)%12!=0||i32(vm,8)!=(vm.length-24)/12)
                throw new IllegalArgumentException("Resource stream layout unresolved");
            int n=(meta.length-16)/37;if(n>100003)throw new IllegalArgumentException("Resource row budget");
            Map<Integer,Integer> var=new HashMap<>();for(int i=24;i<vm.length;i+=12)var.putIfAbsent(i32(vm,i),i);
            List<Map<String,Object>> rows=new ArrayList<>();Set<Integer> seen=new HashSet<>();
            int inactive=0,held=0;
            for(int i=0;i<n;i++) {
                int mp=16+i*37,st=i32(meta,mp+4),en=i+1<n?i32(meta,mp+41):data.length;
                if(st<0||(i==0&&st!=0)||en<=st||en>data.length)throw new IllegalArgumentException("Resource row bounds");
                if(meta[mp]!=0){inactive++;continue;}
                int up=st+(int)map.get(27).get("data_offset");
                if(up<st||up+4>en){held++;continue;}
                int uid=i32(data,up);
                if(!var.containsKey(uid)){held++;continue;}
                if(!seen.add(uid))throw new IllegalArgumentException("Duplicate active resource identity");
                Map<String,Object> fields=new LinkedHashMap<>();
                for(var entry:RESOURCE_FIELDS.entrySet()) {
                    int[] v=entry.getValue();var f=map.get(v[0]);int pos=st+(int)f.get("data_offset");
                    if(pos<st||pos+v[1]>en)throw new IllegalArgumentException("Resource field outside record");
                    fields.put(entry.getKey(),Map.of("offset",pos,"bytes_hex",HexFormat.of().formatHex(data,pos,pos+v[1]),
                        "field_map",f,"secondary_field_map",secondary.get(v[0])));
                }
                int vp=var.get(uid);
                rows.add(Map.of("uid",String.valueOf(uid),"fixed_meta_offset",mp,"fixed_meta_hex",HexFormat.of().formatHex(meta,mp,mp+37),
                    "fixed_data_start",st,"fixed_data_end",en,"var_meta_offset",vp,"var_meta_hex",HexFormat.of().formatHex(vm,vp,vp+12),"fields",fields));
            }
            DirectoryEntry cd=(DirectoryEntry)pd.getEntry("TBkndCal");
            byte[] cm=stream(cd,"FixedMeta"),cv=stream(cd,"FixedData");
            if(cm.length<16||i32(cm,0)!=0xFADFADBA||(cm.length-16)%10!=0||i32(cm,8)!=(cm.length-16)/10)
                throw new IllegalArgumentException("Calendar stream layout unresolved");
            int cn=(cm.length-16)/10;if(cn>100004)throw new IllegalArgumentException("Calendar row budget");
            List<Map<String,Object>> calendars=new ArrayList<>();Set<Integer> cids=new HashSet<>();
            int inactiveCal=0;
            for(int i=0;i<cn;i++) {
                int mp=16+i*10,st=i32(cm,mp+4),en=i+1<cn?i32(cm,mp+14):cv.length;
                if(st<0||(i==0&&st!=0)||en<=st||en>cv.length)throw new IllegalArgumentException("Calendar row bounds");
                if(cm[mp]!=0){inactiveCal++;continue;}
                if((en-st)%12!=0)throw new IllegalArgumentException("Calendar record width");
                for(int j=st;j<en;j+=12) {
                    boolean older=app.endsWith("14.0");
                    int uid=i32(cv,j+(older?0:8));if(uid<=0||!cids.add(uid))throw new IllegalArgumentException("Calendar identity");
                    calendars.add(Map.of("uid",String.valueOf(uid),"base_uid",i32(cv,j+(older?4:0)),"resource_uid",i32(cv,j+(older?8:4)),
                        "fixed_meta_offset",mp,"fixed_meta_hex",HexFormat.of().formatHex(cm,mp,mp+10),"fixed_data_start",st,"fixed_data_end",en,
                        "offset",j,"bytes_hex",HexFormat.of().formatHex(cv,j,j+12)));
                }
            }
            Map<String,Object> out=new LinkedHashMap<>();
            out.put("status","MPP14_NATIVE_RESOURCE_CALENDAR_REVIEW_ONLY");out.put("application_source",app);out.put("project_storage","   114");
            out.put("compobj_sha256",sha(comp));out.put("compobj_version_record_hex",HexFormat.of().formatHex(comp,28,32+len));
            out.put("props_sha256",sha(props));out.put("fixed_meta_sha256",sha(meta));out.put("fixed_data_sha256",sha(data));out.put("var_meta_sha256",sha(vm));
            out.put("map_sha256",sha(maps.get(131093)));out.put("secondary_map_sha256",sha(maps.get(50331669)));
            out.put("map_props_offset",offsets.get(131093));out.put("secondary_map_props_offset",offsets.get(50331669));
            out.put("row_count",n);out.put("inactive_count",inactive);out.put("held_count",held);out.put("resources",rows);
            out.put("calendar_meta_sha256",sha(cm));out.put("calendar_data_sha256",sha(cv));out.put("calendar_meta_rows",cn);
            out.put("calendar_inactive_rows",inactiveCal);out.put("calendars",calendars);
            return out;
        }
    }

    // Native dependency rows: TBkndCons, fixed metadata and fixed 20-byte records.
    // Layout cross-checked against pinned MPXJ 16.11.0 ConstraintFactory.
    // Do not calculate or convert the lag, or omit a source row merely because
    // the exported schedule cannot resolve its endpoints.
    static Map<String,Object> rawRelationLayoutHold(byte[] comp,byte[] meta,byte[] data,int version,String reason) throws Exception {
        // Preserve exact source chunks without interpreting duplicate/irregular
        // pointer layouts as active dependencies. All bytes, including the
        // header, unused slots and incomplete record tails, remain retrievable.
        List<Map<String,Object>> chunks=new ArrayList<>();
        for(String name:List.of("FixedMeta","FixedData")) {
            byte[] source=name.equals("FixedMeta")?meta:data;
            for(int st=0;st<source.length;st+=65536)
                chunks.add(Map.of("stream",name,"offset",st,"bytes_hex",HexFormat.of().formatHex(source,st,Math.min(st+65536,source.length))));
        }
        return Map.of("status","MPP_NATIVE_RELATION_RAW_LAYOUT_HOLD","application_version",version,
            "compobj_sha256",sha(comp),"meta_sha256",sha(meta),"data_sha256",sha(data),
            "meta_bytes",meta.length,"data_bytes",data.length,"reason",reason,"chunks",chunks);
    }
    static Map<String,Object> nativeRelations(Path src) throws Exception {
        try(POIFSFileSystem fs=new POIFSFileSystem(src.toFile(),true)) {
            DirectoryEntry root=fs.getRoot();
            if(!root.hasEntry("   114"))throw new IllegalArgumentException("MPP14 native relation layout required");
            byte[] comp=stream(root,"\u0001CompObj");
            if(comp.length<33)throw new IllegalArgumentException("CompObj header");
            int len=i32(comp,28);
            if(len<2||len>128||32+len>comp.length||comp[32+len-1]!=0)throw new IllegalArgumentException("CompObj bounds");
            String app=new String(comp,32,len-1,java.nio.charset.StandardCharsets.US_ASCII);
            if(!app.matches("Microsoft[. ]Project[. ](14|15|16)\\.0"))throw new IllegalArgumentException("Native relation source version unqualified");
            boolean older=app.endsWith("14.0");
            DirectoryEntry cons=(DirectoryEntry)((DirectoryEntry)root.getEntry("   114")).getEntry("TBkndCons");
            byte[] meta=stream(cons,"FixedMeta"),data=stream(cons,"FixedData");
            int version=older?14:app.endsWith("15.0")?15:16;
            if(meta.length<16||i32(meta,0)!=0xFADFADBA||(meta.length-16)%10!=0||
               i32(meta,8)!=(meta.length-16)/10||data.length%20!=0)
                return rawRelationLayoutHold(comp,meta,data,version,"Native relation stream layout/count differs");
            int count=(meta.length-16)/10;
            if(count>100000||data.length/20>100000)throw new IllegalArgumentException("Native relation record budget");
            List<Map<String,Object>> rows=new ArrayList<>();Set<Integer> activeOffsets=new HashSet<>();
            for(int i=0;i<count;i++) {
                int mp=16+i*10,st=i32(meta,mp+4),flag=u16(meta,mp);
                if(st<0||st%20!=0||st>data.length-20)return rawRelationLayoutHold(comp,meta,data,version,"Native relation row bounds");
                if(flag==0&&!activeOffsets.add(st))return rawRelationLayoutHold(comp,meta,data,version,"Duplicate active native relation offset");
                Map<String,Object> row=new LinkedHashMap<>();
                row.put("uid",String.valueOf(i32(data,st)));
                row.put("meta_offset",mp);row.put("meta_hex",HexFormat.of().formatHex(meta,mp,mp+10));
                row.put("data_offset",st);row.put("data_hex",HexFormat.of().formatHex(data,st,st+20));
                row.put("deleted_flag_raw",flag);row.put("predecessor_uid",i32(data,st+4));
                row.put("successor_uid",i32(data,st+8));row.put("relation_type_code",u16(data,st+12));
                row.put("lag_raw",i32(data,st+(older?16:14)));row.put("lag_unit_code",u16(data,st+(older?14:18)));
                rows.add(row);
            }
            return Map.of("status","MPP_NATIVE_RELATION_SOURCE_REVIEW_ONLY","application_version",older?14:app.endsWith("15.0")?15:16,
                "compobj_sha256",sha(comp),"meta_sha256",sha(meta),"data_sha256",sha(data),
                "meta_count",count,"data_count",data.length/20,"rows",rows);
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
        try {
            Map<String,Object> fixed=nativeFixedFields(project,src);
            Object manual=fixed.remove("manual_lane"),manualHold=fixed.remove("manual_lane_hold");
            if(manual!=null)receipt.put("native_manual",manual);
            if(manualHold!=null)receipt.put("native_manual_hold",manualHold);
            receipt.put("native_fixed",fixed);
        }
        catch(Exception ex) { receipt.put("native_fixed_hold",ex.getClass().getSimpleName()+": "+ex.getMessage()); }
        try {receipt.put("native_assignments",nativeAssignments(src));}
        catch(Exception ex) {receipt.put("native_assignments_hold",ex.getClass().getSimpleName()+": "+ex.getMessage());}
        try {receipt.put("native_resource_calendar",nativeResourceCalendar(src));}
        catch(Exception ex) {receipt.put("native_resource_calendar_hold",ex.getClass().getSimpleName()+": "+ex.getMessage());}
        try {receipt.put("native_relations",nativeRelations(src));}
        catch(Exception ex) {receipt.put("native_relations_hold",ex.getClass().getSimpleName()+": "+ex.getMessage());}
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
