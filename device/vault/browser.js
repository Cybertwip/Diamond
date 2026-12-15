// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Run inside the isolated localhost test page only.
const bytes = b => new Uint8Array(b);
const random = () => crypto.getRandomValues(bytes(32));
const b64 = b => btoa(String.fromCharCode(...bytes(b)));
const un64 = b => Uint8Array.from(atob(b), c => c.charCodeAt(0));
const check = (b, why) => { if (!b) throw Error(why) };
const hash = async data => bytes(await crypto.subtle.digest("SHA-256", data));
const utf8 = s => new TextEncoder().encode(s);
const alg = {name:"ECDSA", namedCurve:"P-256"};
const rp = "localhost";
const request = {rpId:rp, userVerification:"required", timeout:12000};
const url64 = b => b64(b).replaceAll("+","-").replaceAll("/","_").replace(/=+$/,"");

function rawSignature(der) {
  check(der[0]===48 && der[1]===der.length-2,"bad DER");
  const out = bytes(64);
  let i = 2;
  for (const end of [32,64]) {
    check(der[i++]===2,"bad integer");
    let n = der[i++];
    if (n===33 && der[i]===0) {i++;n--}
    check(n>0 && n<=32 && i+n<=der.length,"bad length");
    out.set(der.slice(i,i+n),end-n);
    i+=n;
  }
  check(i===der.length,"trailing data");
  return out;
}
async function verify(reg,id,pub,signed,sig,clientHash) {
  const rpHash = await hash(utf8(rp));
  for (const data of [reg,signed]) {
    check(b64(data.slice(0,32))===b64(rpHash),"RP hash");
    check((data[32]&5)===5,"missing presence or verification");
  }
  check(reg[32]&64,"missing attested data");
  const len = (reg[53]<<8)|reg[54];
  check(len>0 && b64(id)===b64(reg.slice(55,55+len)),"credential id");
  const key = await crypto.subtle.importKey("spki",pub,alg,false,["verify"]);
  const signature = rawSignature(sig);
  const payload = bytes([...signed,...clientHash]);
  const valid = () => crypto.subtle.verify({...alg,hash:"SHA-256"},key,signature,payload);
  check(await valid(),"signature");
  payload[payload.length-1]^=1;
  check(!(await valid()),"accepted modified challenge");
}
async function ceremony() {
  const make = random(), get = random();
  const registered = await navigator.credentials.create({publicKey:{
    challenge:make,rp:{id:rp,name:"Diamond Vault test"},
    user:{id:random(),name:"local",displayName:"Local test"},
    pubKeyCredParams:[{type:"public-key",alg:-7}],
    authenticatorSelection:{authenticatorAttachment:"cross-platform",residentKey:"required",userVerification:"required"},
    timeout:12000
  }});
  const assertion = await navigator.credentials.get({publicKey:{...request,challenge:get}});
  const hashes=[];
  for (const [cred,type,challenge] of [[registered,"webauthn.create",make],[assertion,"webauthn.get",get]]) {
    const raw=cred.response.clientDataJSON;
    const data=JSON.parse(new TextDecoder().decode(raw));
    check(data.origin===location.origin && data.type===type && data.challenge===url64(challenge),"client data");
    hashes.push(await hash(raw));
  }
  await verify(bytes(registered.response.getAuthenticatorData()),bytes(assertion.rawId),
    registered.response.getPublicKey(),bytes(assertion.response.authenticatorData),
    bytes(assertion.response.signature),hashes[1]);
  try {
    await navigator.credentials.get({publicKey:{...request,challenge:random(),rpId:"invalid.localhost"}});
    throw Error("invalid RP accepted");
  } catch (e) { check(e.name==="SecurityError","RP rejection "+e.name) }
  return hashes.map(b64);
}
async function software(v,hashes){
  await verify(un64(v.registered),un64(v.id),un64(v.public),un64(v.signed),un64(v.signature),un64(hashes[1]));
  return true;
}
