const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

test('view workflow refreshes the playing timeline after editor flush and before replacing the view',async()=>{
  const {createViewWorkflows}=await loadModule(vm.createContext({}),'workflows.js');
  const order=[];
  let viewed={uid:'a'};
  const session={begin:()=>1,isCurrent:()=>true};
  const workflow=createViewWorkflows({
    session,viewMode:()=>'lrc',viewedSong:()=>viewed,isReplacing:()=>false,
    beforeLeave:async()=>{order.push('flush-editor');return true;},
    beforeViewChange:(from,to)=>order.push(['refresh-playing-timeline',from.uid,to]),
    finishLeave:()=>order.push('finish-leave'),selectedEditorLid:()=>null,clearToast(){},
    loadDocument:async(ref,_mode,_request,commit)=>{
      order.push('load-next-view');
      viewed={uid:String(ref)};
      commit(viewed,true);
      return true;
    },
    playingUid:()=>'a',loadSource(){},playFromStart(){},resetReaderScroll(){},
    syncReaderToPlayback(){},syncReaderToSelection(){},confirm:async()=>true,api:async()=>({ok:true}),
    done(){},flash(){},refreshLibrary(){},setVersion(){},cancelRematch(){},syncModes(){},
  });
  assert.equal(await workflow.switchViewedSong('b'),true);
  assert.deepEqual(order.slice(0,3),[
    'flush-editor',
    ['refresh-playing-timeline','a','b'],
    'load-next-view',
  ]);
});
