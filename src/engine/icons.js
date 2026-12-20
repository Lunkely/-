// Shared vector sprite. Every symbol uses the same 24-unit grid and inherits the interface colour.
const paths={
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  heat:'M4 20h16M7 16C2 11 12 8 7 3m5 13c-5-5 5-8 0-13m5 13c-5-5 5-8 0-13',
  battery:'M2 7h17v10H2zM22 10v4M6 10v4m4-4v4m4-4v4',
  network:'M9 3h6v5H9zM12 8v5M5 16v-3h14v3M2 16h6v5H2zm14 0h6v5h-6z',
  energy:'M14 2L4 14h7l-1 8 10-13h-7z',
  transport:'M5 15V5q0-3 7-3t7 3v10q0 3-3 3H8q-3 0-3-3M5 11h14M9 18l-4 4m10-4 4 4M8 14h1m6 0h1M12 4v7',
  industry:'M2 21V10l6 3v-3l6 3v-3l3 1 1-8h3l1 18zM6 17h1m4 0h1m4 0h1',
  medicine:'M9 3h6v6h6v6h-6v6H9v-6H3V9h6z',
  it:'M6 6h12v12H6zM10 10h4v4h-4zM9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4',
  robotics:'M5 21h14M9 21v-4h6v4M11 17 5 9a3 3 0 0 1 2-5l9 1v4H9l6 8M16 5l4-2m-4 6 4 2',
  agriculture:'M12 22V9q-6-4 0-8 6 4 0 8M12 13q-8 0-8-7 8 0 8 7 8 0 8-7-8 0-8 7M12 19q-8 0-8-6 8 0 8 6 8 0 8-6-8 0-8 6',
  ecology:'M4 20 16 8M7 17C1 5 14 6 20 3q1 20-13 14Z',
  communications:'M12 8 8 21m4-13 4 13M9 17h6M8 4Q4 8 8 12M16 4q4 4 0 8M5 2q-6 6 0 12M19 2q6 6 0 12',
  space:'M19 12a7 7 0 1 1-14 0 7 7 0 1 1 14 0M5 11C-9 25 29 9 21 7l-3 1',
  materials:'M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10M7 5l9 5',
  defense:'M12 2 3 6v5q0 6 9 11 9-5 9-11V6zM8 12l3 3 5-6',
  water:'M12 2C10 6 5 10 5 14a7 7 0 1 0 14 0c0-4-5-8-7-12ZM9 14q0 3 3 3',
  pollution:'M3 10h13a4 4 0 1 0-4-4M3 14h16a2 2 0 1 1-2 2M3 18h6a2 2 0 1 1-2 2',
  weather:'M7 16a4 4 0 1 1 0-8 6 6 0 0 1 12 2 3 3 0 0 1 0 6zM7 19l-1 2m6-2-1 2m6-2-1 2',
  politics:'M2 9l10-6 10 6zM6 12v6m6-6v6m6-6v6M3 21h18',
  world:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2q-8 10 0 20 8-10 0-20',
  economy:'M3 21h18M5 17v-5m6 5V8m6 9V4',
  diplomacy:'M5 22V3c5-5 9 5 15 0v11c-6 5-10-5-15 0',
  infantry:'M5 6l7 4 7-4M5 11l7 4 7-4M5 16l7 4 7-4',
  tank:'M5 13h14a3 3 0 0 1 0 6H5a3 3 0 0 1 0-6M6 12l2-5h6l2 5m-1-4h7M7 16h1m4 0h1m4 0h1',
  apc:'M3 16V9h12l6 4v3M5 16a2 2 0 1 0 4 0 2 2 0 0 0-4 0m10 0a2 2 0 1 0 4 0 2 2 0 0 0-4 0M9 16h6',
  artillery:'M4 18h5L21 5M8 14l7 5h5M4 12l3-3 2 2M5 16a2 2 0 1 0 4 0 2 2 0 0 0-4 0',
  aircraft:'M12 2l2 7 8 5v2l-8-2v4l2 3h-8l2-3v-4l-8 2v-2l8-5z',
  helicopter:'M8 5h12m-6 0v4M2 8l3 4h4c5-6 12-3 12 3H9v-3M9 19h12m-8-4v4m5-4v4',
  drone:'M5 5l14 14M5 19 19 5M2 5a3 3 0 1 0 6 0 3 3 0 1 0-6 0m14 0a3 3 0 1 0 6 0 3 3 0 1 0-6 0M2 19a3 3 0 1 0 6 0 3 3 0 1 0-6 0m14 0a3 3 0 1 0 6 0 3 3 0 1 0-6 0',
  air_defense:'M3 15a9 9 0 1 1 18 0M7 15a5 5 0 1 1 10 0m-5 0 7-8M4 19h16',
  missile:'M7 13 15 5l6-2-2 6-8 8zM3 21l4-4m-4-1 2-2m3 7 2-2',
  launcher:'M3 15h18v4H3zM6 12l11-9 2 3-8 6z',
  missile_silo:'M3 21h18M6 21V9l6-6 6 6v12M6 10h12M12 10v11',
  ship:'M3 13l9-3 9 3-4 6H7zM7 11V6h10v5M12 6V3M4 22h16',
  back:'M20 12H4m7-7-7 7 7 7',
};
export function icon(key){
  const ns='http://www.w3.org/2000/svg';
  if(!document.getElementById('meridian-icons')){
    const sheet=document.createElementNS(ns,'svg');
    sheet.id='meridian-icons';
    sheet.style.display='none';
    for(const [id,d] of Object.entries(paths)){
      const symbol=document.createElementNS(ns,'symbol'),path=document.createElementNS(ns,'path');
      symbol.id='mi-'+id;
      symbol.setAttribute('viewBox','0 0 24 24');
      path.setAttribute('d',d);
      symbol.append(path);
      sheet.append(symbol);
    }
    document.body.append(sheet);
  }
  const svg=document.createElementNS(ns,'svg'),use=document.createElementNS(ns,'use');
  svg.setAttribute('class','meridianIcon');
  svg.setAttribute('aria-hidden','true');
  use.setAttribute('href','#mi-'+(Object.hasOwn(paths,key)?key:'world'));
  svg.append(use);
  return svg;
}
export function techIcon(t){
  const label=t.track||t.name;
  const topics=[
    [/солнеч|инсоляц/i,'sun'],[/накопител|аккумулятор/i,'battery'],[/тепл|термальн/i,'heat'],
    [/погод|метео|климат/i,'weather'],[/сточн|водо|гидро|орошен|вода|воды/i,'water'],
    [/воздух|выброс|отход|загряз|ветро/i,'pollution'],[/сети|сетев/i,'network'],
    [/судостро/i,'ship'],[/полупроводник|микросхем/i,'it'],[/контроль качества/i,'defense']
  ];
  return icon(topics.find(([pattern])=>pattern.test(label))?.[1]||t.branch);
}
