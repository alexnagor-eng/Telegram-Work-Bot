import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../src/telegram_work_bot/web/assets.py',import.meta.url),'utf8');
const setup=source.slice(source.indexOf('function setupNavigation()'),source.indexOf('const logoutButton'));
class Node {
 constructor(doc){this.doc=doc;this.attrs={};this.handlers={};this.hidden=false;this.inert=false;this.children=[];}
 addEventListener(k,f){this.handlers[k]=f}
 fire(k,event={}){this.handlers[k]?.(event)}
 setAttribute(k,v){this.attrs[k]=v}
 removeAttribute(k){delete this.attrs[k]}
 querySelectorAll(){return this.children.slice(1)}
 contains(n){return n===this||this.children.includes(n)}
 focus(){this.doc.activeElement=this}
}
const doc={activeElement:null,handlers:{},addEventListener(k,f){this.handlers[k]=f}};
const toggle=new Node(doc), sidebar=new Node(doc), close=new Node(doc), backdrop=new Node(doc), topbar=new Node(doc), content=new Node(doc),footer=new Node(doc),link=new Node(doc);
sidebar.children=[close,link];
const cls=new Set();
doc.body={classList:{add(k){cls.add(k)},toggle(k,v){v?cls.add(k):cls.delete(k)}}};
doc.getElementById=k=>({'nav-toggle':toggle,'app-sidebar':sidebar,'nav-close':close,'nav-backdrop':backdrop,content}[k]);
doc.querySelector=k=>({'.topbar':topbar,'.footer':footer}[k]);
const media={matches:true,addEventListener(k,f){this.change=f}};
const win={matchMedia:()=>media,addEventListener(){}};
const storage={value:null,getItem(){return this.value},setItem(k,v){this.value=v}};
vm.runInNewContext(setup,{document:doc,window:win,localStorage:storage});
assert.equal(toggle.hidden,false);assert.equal(toggle.attrs['aria-expanded'],'false');assert.equal(backdrop.hidden,true);
toggle.fire('click');assert(cls.has('nav-mobile-open'));assert.equal(sidebar.attrs['aria-modal'],'true');assert.equal(doc.activeElement,close);assert(content.inert&&topbar.inert&&footer.inert);
doc.handlers.keydown({key:'Tab',shiftKey:true,preventDefault(){}});assert.equal(doc.activeElement,link);
doc.handlers.keydown({key:'Tab',shiftKey:false,preventDefault(){}});assert.equal(doc.activeElement,close);
doc.handlers.keydown({key:'Escape',preventDefault(){}});assert(!cls.has('nav-mobile-open'));assert.equal(doc.activeElement,toggle);assert(!content.inert);
toggle.fire('click');backdrop.fire('click');assert.equal(backdrop.hidden,true);
toggle.fire('click');close.fire('click');assert.equal(toggle.attrs['aria-expanded'],'false');
toggle.fire('click');sidebar.fire('click',{target:{closest:()=>link}});assert.equal(toggle.attrs['aria-expanded'],'false');
media.matches=false;media.change();assert.equal(toggle.attrs['aria-expanded'],'true');
toggle.fire('click');assert(cls.has('nav-collapsed'));assert.equal(storage.value,'1');assert(!content.inert);
toggle.fire('click');assert(!cls.has('nav-collapsed'));assert.equal(storage.value,'0');
media.matches=true;media.change();toggle.fire('click');media.matches=false;media.change();assert(!content.inert&&!cls.has('nav-mobile-open'));assert.equal(sidebar.attrs['aria-modal'],undefined);
console.log('NAV_STATE_PASS: initial mobile collapse, toggle, backdrop, close, Escape, Tab loop, link click, desktop collapse and persistence, viewport transition.');
