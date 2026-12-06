"""Expose one bounded authenticated aggregate, never raw table privileges."""

from alembic import op

revision = "0009_operational_metrics"
down_revision = "0008_confirmed_tickets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(r"""
CREATE FUNCTION public.opspilot_service_metrics(
 p_token_hash text, p_region text, p_bs date, p_be date, p_cs date, p_ce date
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
SET TimeZone = 'UTC'
AS $$
DECLARE
 v_user text;
 v_org text;
 v_role text;
 v_expiry timestamptz;
 v_rows jsonb;
 v_count bigint;
 v_invalid boolean;
 v_fingerprint text;
 v_daily jsonb;
BEGIN
 IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$'
 OR p_region IS NULL OR p_region NOT IN ('SG','MY')
 OR p_bs IS NULL OR p_be IS NULL OR p_cs IS NULL OR p_ce IS NULL
 OR p_be-p_bs NOT BETWEEN 1 AND 31 OR p_ce-p_cs <> p_be-p_bs
 OR NOT (p_be<=p_cs OR p_ce<=p_bs)
 OR LEAST(p_bs,p_cs)<DATE '2026-09-01'
 OR GREATEST(p_be,p_ce)>DATE '2026-10-01' THEN
   RAISE EXCEPTION 'Invalid metric parameters' USING ERRCODE='22023';
 END IF;
 SELECT s.user_id,s.org_id,mb.role,s.expires_at
 INTO v_user,v_org,v_role,v_expiry
 FROM public.sessions s
 JOIN public.users u ON u.id=s.user_id
 JOIN public.memberships mb ON mb.user_id=s.user_id AND mb.org_id=s.org_id
 WHERE s.token_hash=p_token_hash AND s.revoked_at IS NULL
 AND s.csrf_hash IS NOT NULL AND s.expires_at>clock_timestamp()
 AND mb.active AND mb.role IN ('service','analyst','admin')
 AND (SELECT count(*) FROM public.memberships x
      WHERE x.user_id=s.user_id AND x.active)=1;
 IF v_user IS NULL THEN
   RAISE EXCEPTION 'Current aggregate authority unavailable' USING ERRCODE='42501';
 END IF;
 WITH scoped AS MATERIALIZED (
   SELECT o.* FROM public.orders o
   WHERE o.org_id=v_org AND (v_role<>'service' OR o.owner_user_id=v_user)
   AND o.region=p_region
   AND ((o.promised_at>=p_bs::timestamp AT TIME ZONE 'UTC'
         AND o.promised_at<p_be::timestamp AT TIME ZONE 'UTC')
     OR (o.promised_at>=p_cs::timestamp AT TIME ZONE 'UTC'
         AND o.promised_at<p_ce::timestamp AT TIME ZONE 'UTC'))
   ORDER BY o.id LIMIT 10001
 )
 SELECT count(*),
 coalesce(bool_or(o.currency<>CASE p_region WHEN 'SG' THEN 'SGD' ELSE 'MYR' END
   OR o.created_at>=TIMESTAMPTZ '2026-10-01T00:00:00Z'
   OR o.delivered_at>=TIMESTAMPTZ '2026-10-01T00:00:00Z'
   OR o.cancelled_at>=TIMESTAMPTZ '2026-10-01T00:00:00Z'
   OR fi.id IS NULL OR fi.dataset_version<>'synthetic-commerce-v1'
   OR fi.as_of<>TIMESTAMPTZ '2026-10-01T00:00:00Z'
   OR fi.manifest_sha256<>
   '6c08045ddf707b64504a7f1bd1da817f0a45f0132fbb56bf4dcf17f3615856db'),false),
 encode(sha256(convert_to(coalesce(
 string_agg(to_jsonb(o)::text,E'\n' ORDER BY o.id),''),'UTF8')),'hex'),
 coalesce(jsonb_agg(jsonb_build_object(
   'promised_at',o.promised_at,'status',o.status,'delivered_at',o.delivered_at
 ) ORDER BY o.id),'[]'::jsonb)
 INTO v_count,v_invalid,v_fingerprint,v_rows
 FROM scoped o LEFT JOIN public.fixture_imports fi ON fi.id=o.source_import_id;
 IF v_count>10000 OR v_invalid THEN
   RAISE EXCEPTION 'Scoped metric data unavailable' USING ERRCODE='22000';
 END IF;
 WITH periods(label,starts,ends) AS (
   VALUES ('baseline',p_bs,p_be),('current',p_cs,p_ce)
 ), days AS (
   SELECT p.label,d::date AS day FROM periods p
   CROSS JOIN LATERAL generate_series(p.starts::timestamp,
       p.ends::timestamp-INTERVAL '1 day',INTERVAL '1 day') d
 ), facts AS (
   SELECT x.promised_at,x.status,x.delivered_at
   FROM jsonb_to_recordset(v_rows)
     AS x(promised_at timestamptz,status text,delivered_at timestamptz)
 ), buckets AS (
   SELECT d.label,d.day,
    count(f.promised_at) FILTER(WHERE f.status<>'cancelled') AS eligible,
    count(f.promised_at) FILTER(WHERE f.status<>'cancelled'
      AND (f.delivered_at IS NULL OR f.delivered_at>f.promised_at)) AS delayed
   FROM days d LEFT JOIN facts f
    ON (f.promised_at AT TIME ZONE 'UTC')::date=d.day
    AND f.promised_at<TIMESTAMPTZ '2026-10-01T00:00:00Z'
   GROUP BY d.label,d.day
 )
 SELECT jsonb_agg(jsonb_build_object('period',label,'day',day,
   'eligible_orders',eligible,'delayed_orders',delayed) ORDER BY label,day)
 INTO v_daily FROM buckets;
 IF v_expiry<=clock_timestamp() THEN
   RAISE EXCEPTION 'Current aggregate authority expired' USING ERRCODE='42501';
 END IF;
 RETURN jsonb_build_object('rows',v_daily,'snapshot_sha256',v_fingerprint,
   'scoped_rows',v_count,'user_id',v_user,'org_id',v_org,'role',v_role);
END $$;
REVOKE ALL ON FUNCTION public.opspilot_service_metrics(text,text,date,date,date,date)
 FROM PUBLIC;
""")


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION public.opspilot_service_metrics(text,text,date,date,date,date)"
    )
