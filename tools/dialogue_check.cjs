const {chromium}=require(process.env.FENJING_PLAYWRIGHT||'playwright');
const assert=require('node:assert/strict');
const [url,source,root]=process.argv.slice(2);
(async()=>{
 const browser=await chromium.launch({channel:process.env.FENJING_BROWSER_CHANNEL,headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.goto(url);await page.waitForFunction(()=>!document.querySelector('#sendBtn').disabled);
  await page.click('#episodesTab');await page.fill('#directory',source);await page.click('#scanBtn');
  await page.waitForSelector('.episode-card',{state:'attached'});
  await page.locator('#dialogueBookFile').setInputFiles({name:'参考台词.txt',mimeType:'text/plain',buffer:Buffer.from('第01集\n阿林：“小雨，你出来看一下。”\n小雨：“明天我们回家。”\n第02集\n旁白：这是第二集')});
  await page.waitForFunction(()=>document.querySelector('#dialogueBookSummary').textContent.includes('2 集'));
  assert.ok((await page.locator('#dialoguePreviewText').textContent()).includes('小雨，你出来看一下'));
  await page.selectOption('#dialoguePreviewEpisode','2');
  await page.waitForFunction(()=>document.querySelector('#dialoguePreviewText').textContent.includes('这是第二集'));
  const bookId=await page.inputValue('#dialogueBook');assert.ok(bookId);
  assert.equal(await page.evaluate(()=>state.jobs.length),0);
  await page.reload();await page.waitForFunction(()=>!document.querySelector('#sendBtn').disabled);
  await page.click('#episodesTab');assert.equal(await page.inputValue('#dialogueBook'),bookId);
  await page.waitForFunction(()=>document.querySelector('#newPreviewStatus').textContent.startsWith('精确预览'));
  await page.screenshot({path:root+'/dialogue-settings.png',fullPage:true});
  const task=await page.evaluate(()=>({project_id:state.project.id,episodes:[1],options:options()}));
  const response=await page.request.post(url+'/api/drama/jobs',{data:task});assert.ok(response.ok(),await response.text());
  const job=await response.json();
  async function waitJob(){
   const deadline=Date.now()+60000;
   while(Date.now()<deadline){
    const data=await(await page.request.get(url+'/api/drama/jobs/'+job.id)).json();
    if(data.status==='completed')return;
    if(['failed','partial','cancelled'].includes(data.status))throw Error(JSON.stringify(data));
    await new Promise(resolve=>setTimeout(resolve,150));
   }
   throw Error('Task timed out');
  }
  await waitJob();
  await page.evaluate(async id=>{await refreshJobs();await openReview(id,1)},job.id);
  assert.deepEqual(errors,[]);
  assert.equal(await page.locator('#subtitleDialog').evaluate(element=>element.open),true,await page.locator('#toast').textContent());
  await page.waitForSelector('#subtitleDialog[open]');
  assert.equal(await page.locator('.cue .text').first().inputValue(),'小雨，你出来看一下。');
  assert.equal(await page.locator('.cue .start').first().inputValue(),'0.100');
  assert.equal(await page.locator('.cue .end').first().inputValue(),'1.800');
  assert.equal(await page.locator('.cue.low').count(),1);
  assert.ok((await page.locator('#dialogueReview').textContent()).includes('鱼 → 雨'));
  await page.locator('#dialogueReview').evaluate(element=>element.open=true);
  await page.waitForFunction(()=>document.querySelector('#reviewVideo').readyState>=2);
  await page.locator('#reviewVideo').evaluate(element=>element.currentTime=.6);
  await page.screenshot({path:root+'/dialogue-review.png',fullPage:true});
  await page.check('#onlyLowConfidence');assert.equal(await page.locator('.cue:visible').count(),1);await page.uncheck('#onlyLowConfidence');
  await page.locator('.cue .text').first().fill('手动确认');await page.click('#saveAndRender');
  await waitJob();
  const data=await(await page.request.get(url+'/api/drama/jobs/'+job.id+'/episodes/1/subtitles')).json();
  assert.equal(data.cues[0].text,'手动确认');assert.equal(data.original_cues[0].text,'小鱼，你出来看一下。');
  assert.equal(data.dialogue_review.corrected_cues,1);
  await page.setViewportSize({width:390,height:844});await page.click('#episodesTab');
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2));
  await page.screenshot({path:root+'/dialogue-mobile.png',fullPage:true});
  assert.deepEqual(errors,[]);console.log('DIALOGUE_UI_OK');
 }finally{await browser.close()}
})().catch(error=>{console.error(error);process.exit(1)});
