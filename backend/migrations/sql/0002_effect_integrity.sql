-- At commit, consumption and the ticket/result/audit/event effect must agree.
-- Row locking serializes competing transactions for the same confirmation.
CREATE FUNCTION enforce_effect_integrity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    grant_id varchar(64);
    consumed timestamptz;
    ticket_count integer;
    committed_count integer;
BEGIN
    IF TG_TABLE_NAME = 'confirmations' THEN
        grant_id := COALESCE(NEW.id, OLD.id);
    ELSE
        grant_id := COALESCE(NEW.confirmation_id, OLD.confirmation_id);
    END IF;
    SELECT consumed_at INTO consumed FROM confirmations WHERE id = grant_id FOR UPDATE;
    SELECT count(*) INTO ticket_count FROM tickets WHERE confirmation_id = grant_id;
    SELECT count(*) INTO committed_count FROM action_results
      WHERE confirmation_id = grant_id AND status = 'committed';
    IF (consumed IS NULL AND (ticket_count <> 0 OR committed_count <> 0))
       OR (consumed IS NOT NULL AND (ticket_count <> 1 OR committed_count <> 1)) THEN
        RAISE EXCEPTION 'Confirmation effect must commit atomically' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;
CREATE CONSTRAINT TRIGGER confirmation_effect
AFTER INSERT OR UPDATE OR DELETE ON confirmations DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION enforce_effect_integrity();
CREATE CONSTRAINT TRIGGER ticket_effect
AFTER INSERT OR UPDATE OR DELETE ON tickets DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION enforce_effect_integrity();
CREATE CONSTRAINT TRIGGER result_effect
AFTER INSERT OR UPDATE OR DELETE ON action_results DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION enforce_effect_integrity();
-- A grant and its action binding cannot be repurposed after creation.
CREATE FUNCTION preserve_effect_binding() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'confirmations' THEN
        IF (to_jsonb(NEW) - 'consumed_at') IS DISTINCT FROM (to_jsonb(OLD) - 'consumed_at')
           OR (OLD.consumed_at IS NOT NULL AND NEW.consumed_at IS DISTINCT FROM OLD.consumed_at) THEN
            RAISE EXCEPTION 'Confirmation binding is immutable' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'resume_intents' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'Resume intent is immutable' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.confirmation_id IS DISTINCT FROM OLD.confirmation_id THEN
            RAISE EXCEPTION 'Effect binding is immutable' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_confirmation BEFORE UPDATE ON confirmations
FOR EACH ROW EXECUTE FUNCTION preserve_effect_binding();
CREATE TRIGGER immutable_intent BEFORE UPDATE ON resume_intents
FOR EACH ROW EXECUTE FUNCTION preserve_effect_binding();
CREATE TRIGGER immutable_ticket_binding BEFORE UPDATE ON tickets
FOR EACH ROW EXECUTE FUNCTION preserve_effect_binding();
CREATE TRIGGER immutable_result_binding BEFORE UPDATE ON action_results
FOR EACH ROW EXECUTE FUNCTION preserve_effect_binding();
