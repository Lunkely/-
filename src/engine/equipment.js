import {el} from './api.js';

export function photoCredit(model) {
  const credit=model.photo_credit;
  if(!credit)return model.photo?['Иллюстрация семейства']:[];
  const label=['Фото',credit.author,credit.license].filter(Boolean).join(' · ');
  return [el('a',{href:credit.source,target:'_blank',rel:'noopener noreferrer',
    style:{color:'#95cfc5',display:'block',margin:'5px 0',overflowWrap:'anywhere'}},label)];
}
