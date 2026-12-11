ALTER TABLE api_connector
    ADD auth_mode NVARCHAR(20) NOT NULL
      CONSTRAINT DF_api_connector_auth_mode DEFAULT ('k3cloud');
