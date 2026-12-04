-- Atomic ticket purchase, callable from the API via Supabase RPC:
--   supabase.rpc('create_order', {p_user_id, p_items, p_payment_method})
--
-- Same logic as 04_transaction.sql, packaged as a function. A function body runs
-- inside a single transaction, so any RAISE (or a failed CHECK constraint) rolls
-- back every insert/update made so far -- nothing is half-saved.
--
-- p_items is a JSON array: [{"ticket_type_id": 1, "quantity": 2}, ...]
-- Returns the new order_id.
--
-- Error codes the API maps to HTTP responses:
--   P0002 (no_data_found)    -> 404  unknown user or ticket type
--   23514 (check_violation)  -> 409  not enough tickets left
--   22023 (invalid_parameter)-> 422  bad quantity / empty order

CREATE OR REPLACE FUNCTION create_order(
    p_user_id        INT,
    p_items          JSONB,
    p_payment_method TEXT DEFAULT 'card'
) RETURNS INT
LANGUAGE plpgsql
AS $$
DECLARE
    v_order_id  INT;
    v_total     DECIMAL(10,2) := 0;
    v_item      JSONB;
    v_tt        ticket_types%ROWTYPE;
    v_qty       INT;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users WHERE user_id = p_user_id) THEN
        RAISE EXCEPTION 'User % not found', p_user_id USING ERRCODE = 'P0002';
    END IF;

    IF p_items IS NULL OR jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'Order must contain at least one item' USING ERRCODE = '22023';
    END IF;

    -- Pass 1: lock each ticket type row and check availability.
    -- FOR UPDATE stops two buyers from grabbing the last seats at the same time.
    FOR v_item IN SELECT * FROM jsonb_array_elements(p_items) LOOP
        v_qty := (v_item->>'quantity')::INT;
        IF v_qty IS NULL OR v_qty <= 0 THEN
            RAISE EXCEPTION 'Quantity must be positive' USING ERRCODE = '22023';
        END IF;

        SELECT * INTO v_tt FROM ticket_types
        WHERE ticket_type_id = (v_item->>'ticket_type_id')::INT
        FOR UPDATE;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Ticket type % not found', v_item->>'ticket_type_id' USING ERRCODE = 'P0002';
        END IF;

        IF v_tt.quantity_sold + v_qty > v_tt.quantity_total THEN
            RAISE EXCEPTION 'Only % ''%'' tickets left, requested %',
                v_tt.quantity_total - v_tt.quantity_sold, v_tt.name, v_qty
                USING ERRCODE = '23514';
        END IF;

        v_total := v_total + v_tt.price * v_qty;
    END LOOP;

    -- Pass 2: write the order, its items, the inventory change, and the payment.
    INSERT INTO orders (user_id, total_amount, status)
    VALUES (p_user_id, v_total, 'paid')
    RETURNING order_id INTO v_order_id;

    FOR v_item IN SELECT * FROM jsonb_array_elements(p_items) LOOP
        v_qty := (v_item->>'quantity')::INT;

        INSERT INTO order_items (order_id, ticket_type_id, quantity, unit_price)
        SELECT v_order_id, ticket_type_id, v_qty, price
        FROM ticket_types
        WHERE ticket_type_id = (v_item->>'ticket_type_id')::INT;

        UPDATE ticket_types
        SET quantity_sold = quantity_sold + v_qty
        WHERE ticket_type_id = (v_item->>'ticket_type_id')::INT;
    END LOOP;

    INSERT INTO payments (order_id, amount, method, status)
    VALUES (v_order_id, v_total, p_payment_method, 'succeeded');

    RETURN v_order_id;
END;
$$;
