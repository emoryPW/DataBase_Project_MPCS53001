-- Optional fixture. Run once after 03_sample.sql. All readings below are synthetic.
-- Device 1, one pulse observation per second, starting on 2026-03-01 UTC.
INSERT INTO Reading (DeviceID,UserID,MetricCode,ObservedAt,Value,TimeBasis)
WITH digit AS (
    SELECT 0 AS d UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3
    UNION ALL SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7
    UNION ALL SELECT 8 UNION ALL SELECT 9
), sequence_numbers AS (
    SELECT a.d + 10*b.d + 100*c.d + 1000*d.d + 10000*e.d + 100000*f.d AS n
    FROM digit a CROSS JOIN digit b CROSS JOIN digit c
    CROSS JOIN digit d CROSS JOIN digit e CROSS JOIN digit f
    WHERE f.d < 5
)
SELECT 1, 1, 'pulse', TIMESTAMPADD(SECOND,n,'2026-03-01 00:00:00'), 65 + MOD(n,17), 'UTC'
FROM sequence_numbers;
