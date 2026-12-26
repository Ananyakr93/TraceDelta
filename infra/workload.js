import http from 'k6/http';
import {check} from 'k6';
import exec from 'k6/execution';
const seed=Number(__ENV.SEED||42),rate=Number(__ENV.RATE||20);
export const options={scenarios:{warmup:{executor:'constant-arrival-rate',rate:5,timeUnit:'1s',duration:'2s',preAllocatedVUs:10,maxVUs:20},measure:{executor:'constant-arrival-rate',startTime:'3s',rate,timeUnit:'1s',duration:'10s',preAllocatedVUs:20,maxVUs:50}},thresholds:{'dropped_iterations{scenario:measure}':['count==0']}};
export default function(){
 const sku=1+((seed*7919+exec.scenario.iterationInTest*104729)%100000);
 const response=http.get('http://checkout:8080/work?sku='+sku+'&mode=parallel',{timeout:'4s'});
 check(response,{'checkout succeeds':r=>r.status===200});
}
