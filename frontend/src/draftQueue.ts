import {api, type DeliveryScope} from "./api";

export type Mutation = {
  action:"add"|"edit"; reference:string; id?:string; revision?:number;
  request:{product_id:string;location_id:string;quantity:string;expected_unit_code:string;batch_number?:string;serial_numbers?:string[]};
};
type Sealed={id:string;iv:Uint8Array<ArrayBuffer>;data:ArrayBuffer};
const encoder=new TextEncoder();

function open(){
  return new Promise<IDBDatabase>((resolve,reject)=>{
    const request=indexedDB.open("smartstock-receiving",1);
    request.onupgradeneeded=()=>request.result.createObjectStore("lines",{keyPath:"id"});
    request.onsuccess=()=>resolve(request.result);
    request.onerror=()=>reject(request.error);
    request.onblocked=()=>reject(new Error("storage"));
  });
}
async function transaction<T>(mode:IDBTransactionMode, run:(s:IDBObjectStore)=>IDBRequest<T>){
  const db=await open();
  try{
    return await new Promise<T>((resolve,reject)=>{
      const tx=db.transaction("lines",mode);
      const req=run(tx.objectStore("lines"));
      tx.oncomplete=()=>resolve(req.result);
      tx.onabort=()=>reject(tx.error);
    });
  }finally{db.close();}
}
export async function draftQueue(company:string,warehouse:string){
  const {key,partition}=await api.draftKey(company,warehouse);
  const secret=await crypto.subtle.importKey("raw",Uint8Array.from(atob(key),c=>c.charCodeAt(0)),"AES-GCM",false,["encrypt","decrypt"]);
  const expires=Date.now()+4*3600000;
  const parameters=(id:string,iv:Uint8Array<ArrayBuffer>)=>({name:"AES-GCM",iv,additionalData:encoder.encode(id)});
  async function list(){
    const records:Sealed[]=await transaction("readonly",s=>s.getAll(IDBKeyRange.bound(partition+":",partition+":~")));
    return Promise.all(records.map(async row=>{
      const bytes=await crypto.subtle.decrypt(parameters(row.id,row.iv),secret,row.data);
      const entry=JSON.parse(new TextDecoder().decode(bytes)) as {scope:DeliveryScope;body:Mutation};
      if(entry.scope.company_id!==company || entry.scope.warehouse!==warehouse ||
        !["add","edit"].includes(entry.body.action)) throw new Error("Invalid draft");
      return {id:row.id,...entry};
    }));
  }
  async function add(scope:DeliveryScope,body:Mutation){
    if(Date.now()>=expires || scope.warehouse!==warehouse || scope.company_id!==company) throw new Error("Expired");
    const id=partition+":"+Date.now()+":"+crypto.randomUUID();
    const iv=crypto.getRandomValues(new Uint8Array(12));
    const data=await crypto.subtle.encrypt(parameters(id,iv),secret,encoder.encode(JSON.stringify({scope,body})));
    await transaction("readwrite",s=>s.add({id,iv,data}));
  }
  return {list,add,remove:(id:string)=>transaction("readwrite",s=>s.delete(id))};
}
