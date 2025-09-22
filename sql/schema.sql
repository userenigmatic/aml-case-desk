SELECT * FROM users;


SELECT TOP 5 * FROM cases;


select top 5 * from case_events

select count(*) as num_users from users;
select count(*) as num_cases from cases;
select count(*) as num_events from case_events;

---triage queue - high risk cases(triage)
select top 20
	case_id,
	customer_id,
	risk_score,
	status,
	owner,
	created_at
from cases 
where status in ('New', 'In Review')
order by risk_score desc, created_at desc;

---cases owned by specific analysts('My queue')
select 
	case_id,
	customer_id,
	risk_score,
	status,
	created_at
from cases 
where owner = 'u2'
  and status in ('New', 'In Review')
order by created_at desc;

select 
	case_id,
	customer_id,
	risk_score,
	status,
	created_at
from cases 
where owner = 'u1'
  and status in ('New', 'In Review')
order by created_at desc;

--pulling 10% of closed cases cons, for QA review(QA sampling)
select top 10
	case_id,
	customer_id,
	risk_score,
	disposition,
	reason_code,
	owner
from cases
where status = 'Closed'
  and abs(checksum(case_id)) % 10 = 0;

---history of one case -- events timeline(audit trail)
select
	c.case_id,
	c.customer_id,
	c.risk_score,
	c.status,
	e.ts,
	e.[user],
	e.action,
	e.notes
from cases c
left join case_events e on c.case_id = e.case_id
where c.case_id = 'c10'
order by e.ts asc;