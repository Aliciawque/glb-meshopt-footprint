// Optional reproduction only: node examples/generate.mjs <meshopt package root>
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { writeFileSync } from "node:fs";

if (!process.argv[2]) throw new Error("Pass an already installed meshoptimizer package directory.");
const path = name => pathToFileURL(resolve(process.argv[2], name)).href;
const {MeshoptEncoder} = await import(path("meshopt_encoder.js"));
const {MeshoptDecoder} = await import(path("meshopt_decoder.mjs"));
await Promise.all([MeshoptEncoder.ready, MeshoptDecoder.ready]);
const positions = Buffer.alloc(36);
[0,0,0, 1,0,0, 0,1,0].forEach((value, i) => positions.writeFloatLE(value, i*4));
const compressed = Buffer.from(MeshoptEncoder.encodeVertexBufferLevel(positions, 3, 12, 2, 0));
if (compressed[0] !== 0xa0) throw new Error("Expected EXT-compatible attribute stream v0.");
const decoded = new Uint8Array(36);
MeshoptDecoder.decodeVertexBuffer(decoded, 3, 12, compressed);
if (!Buffer.from(decoded).equals(positions)) throw new Error("Meshopt decode does not match source.");
function pad(buf, byte) {
  return Buffer.concat([buf, Buffer.alloc((-buf.length)&3, byte)]);
}
const EXT = "EXT_meshopt_compression";
for (const embedded of [true, false]) {
  const aligned = pad(compressed, 0);
  const bin = embedded ? Buffer.concat([aligned, positions]) : aligned;
  const doc = {
    asset: {version:"2.0"}, extensionsUsed:[EXT],
    buffers:[{byteLength: embedded ? bin.length : compressed.length}],
    bufferViews:[{
      buffer: embedded ? 0 : 1, byteOffset: embedded ? aligned.length : 0, byteLength:36,
      byteStride:12, target:34962,
      extensions:{[EXT]:{buffer:0,byteLength:compressed.length,byteStride:12,count:3,mode:"ATTRIBUTES"}}
    }],
    accessors:[{bufferView:0,componentType:5126,count:3,type:"VEC3",min:[0,0,0],max:[1,1,0]}],
    meshes:[{primitives:[{attributes:{POSITION:0}}]}],
    nodes:[{mesh:0}], scenes:[{nodes:[0]}], scene:0
  };
  if (!embedded) {
    doc.extensionsRequired = [EXT];
    doc.buffers.push({byteLength:36});
  }
  const json = pad(Buffer.from(JSON.stringify(doc)), 32);
  const header = Buffer.alloc(20);
  header.write("glTF"); header.writeUInt32LE(2,4);
  header.writeUInt32LE(28+json.length+bin.length,8);
  header.writeUInt32LE(json.length,12); header.write("JSON",16);
  const binHeader = Buffer.alloc(8);
  binHeader.writeUInt32LE(bin.length,0); binHeader.write("BIN",4);
  writeFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
                        embedded ? "embedded.glb" : "placeholder.glb"),
                Buffer.concat([header,json,binHeader,bin]));
}
console.log("Decoded both GLBs' shared", compressed.length, "byte meshopt payload into", positions.length, "position bytes.");
