-- 테이블마다 건수와 내용 지문을 낸다 (#159). 읽기만 하고, 키나 닉네임은 나오지 않는다.
-- 두 DB의 결과가 같으면 내용이 같다. 건수와 지문은 공개된 곳에 올리지 않는다.
\set QUIET on
SET default_transaction_read_only = on;
SET TimeZone = 'UTC';

SELECT current_setting('server_version') AS "Postgres",
       (SELECT string_agg(version_num, ',') FROM alembic_version) AS "마이그레이션";

-- 테이블 이름을 적지 않아 테이블이 바뀌어도 고칠 것이 없다
SELECT string_agg(
         format('SELECT %L AS "테이블", count(*) AS "건수", '
                'md5(string_agg(md5(t::text), '''' ORDER BY md5(t::text))) AS "지문" FROM %I.%I t',
                tablename, schemaname, tablename),
         ' UNION ALL ') || ' ORDER BY 1'
  FROM pg_tables WHERE schemaname = 'public'
\gexec
