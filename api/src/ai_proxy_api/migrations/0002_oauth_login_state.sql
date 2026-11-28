-- Bind provider sign-in polling to the latest five-minute browser flow.

ALTER TABLE account ADD COLUMN oauth_state TEXT;
