// 长列表只画看得见的那几行。右边栏某位 AI 的干活记录很长（比如五千次写文件）时用。
(function(root){
  function visibleRange(count,top,height,itemSize=184){const start=Math.max(0,Math.floor(top/itemSize)-3);return {start,end:Math.min(count,Math.ceil((top+height)/itemSize)+3)};}
  // rows: 文字行数组；box: 固定高度、可滚动的容器。每行高度固定，滚动时只换可见的几行。
  class RowWindow{
    // 行高默认读样式里的 --lr-row（和 .lr 的高度同一个数），给了 rowSize 就用给的
    constructor(box,rows,draw,rowSize){this.box=box;this.rows=rows;this.draw=draw;this.fixed=rowSize;this.rowSize=this.measure();this.space=document.createElement('div');this.space.className='rw-space';this.space.style.height=rows.length*this.rowSize+'px';box.replaceChildren(this.space);
      this.pending=false;box.addEventListener('scroll',()=>{if(!this.pending){this.pending=true;requestAnimationFrame(()=>{this.pending=false;this.render();});}});this.render();}
    // 记录在长，换一批行，不重新挂滚动监听
    measure(){if(this.fixed>0)return this.fixed;const v=typeof getComputedStyle==='function'?parseFloat(getComputedStyle(this.box).getPropertyValue('--lr-row')):NaN;return v>0?v:22;}
    setRows(rows){this.rows=rows;this.rowSize=this.measure();this.space.style.height=rows.length*this.rowSize+'px';return this.render();}
    render(){const size=this.measure();if(size!==this.rowSize){this.rowSize=size;this.space.style.height=this.rows.length*size+'px';}const {start,end}=visibleRange(this.rows.length,this.box.scrollTop,this.box.clientHeight||240,this.rowSize);const f=document.createDocumentFragment();
      for(let i=start;i<end;i++){const el=this.draw(this.rows[i],i);el.style.top=i*this.rowSize+'px';f.append(el);}this.space.replaceChildren(f);return end-start;}
  }
  root.CreatorTimeline={visibleRange,RowWindow};if(typeof module!=='undefined')module.exports={visibleRange};
})(typeof window==='undefined'?globalThis:window);
