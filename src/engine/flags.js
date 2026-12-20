import {el} from './api.js';
const codes=new Set(["AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT", "AU", "AW", "AX", "AZ", "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BL", "BM", "BN", "BO", "BQ", "BR", "BS", "BT", "BV", "BW", "BY", "BZ", "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK", "CL", "CM", "CN", "CO", "CP", "CR", "CU", "CV", "CW", "CX", "CY", "CZ", "DE", "DG", "DJ", "DK", "DM", "DO", "DZ", "EC", "EE", "EG", "EH", "ER", "ES", "ET", "EU", "FI", "FJ", "FK", "FM", "FO", "FR", "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL", "GM", "GN", "GP", "GQ", "GR", "GS", "GT", "GU", "GW", "GY", "HK", "HM", "HN", "HR", "HT", "HU", "IC", "ID", "IE", "IL", "IM", "IN", "IO", "IQ", "IR", "IS", "IT", "JE", "JM", "JO", "JP", "KE", "KG", "KH", "KI", "KM", "KN", "KP", "KR", "KW", "KY", "KZ", "LA", "LB", "LC", "LI", "LK", "LR", "LS", "LT", "LU", "LV", "LY", "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK", "ML", "MM", "MN", "MO", "MP", "MQ", "MR", "MS", "MT", "MU", "MV", "MW", "MX", "MY", "MZ", "NA", "NC", "NE", "NF", "NG", "NI", "NL", "NO", "NP", "NR", "NU", "NZ", "OM", "PA", "PC", "PE", "PF", "PG", "PH", "PK", "PL", "PM", "PN", "PR", "PS", "PT", "PW", "PY", "QA", "RE", "RO", "RS", "RU", "RW", "SA", "SB", "SC", "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM", "SN", "SO", "SR", "SS", "ST", "SV", "SX", "SY", "SZ", "TC", "TD", "TF", "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR", "TT", "TV", "TW", "TZ", "UA", "UG", "UM", "UN", "US", "UY", "UZ", "VA", "VC", "VE", "VG", "VI", "VN", "VU", "WF", "WS", "XK", "XX", "YE", "YT", "ZA", "ZM", "ZW"]);
export function flagUrl(cc,fallback){
  if(/^@(empire|reich1871|nlPrince|crown|union|civic|ru-cprf|ru-ldpr|party-[a-z-]+)$/.test(fallback))return '/api/flags/'+cc+'/'+fallback.slice(1)+'.svg';
  if(cc.length>2){
    const admin={ESB:'gb',WSB:'gb',PGA:'us',USG:'us',IOA:'au',CSI:'au',ATC:'au',CLP:'fr'}[cc];
    return admin?'src/flags/'+admin+'.svg':'';
  }
  if(fallback && fallback!==cc && !/^\p{Regional_Indicator}{2}$/u.test(fallback))return '';
  return codes.has(cc)?'src/flags/'+cc.toLowerCase()+'.svg':'';
}
export function flag(cc,fallback){
  const src=flagUrl(cc,fallback);
  return src?el('img',{alt:cc,loading:'lazy',src,style:{width:'28px',height:'21px',borderRadius:'4px',verticalAlign:'middle',marginRight:'5px'}}):(cc.length===2||fallback&&fallback!==cc&&!/^\p{Regional_Indicator}{2}$/u.test(fallback))?fallback:el('span',{class:'neutralTerritory',title:'Территория без отдельного флага'},'○');
}
