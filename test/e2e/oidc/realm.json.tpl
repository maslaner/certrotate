{
  "realm": "corp",
  "enabled": true,
  "sslRequired": "none",
  "registrationAllowed": false,
  "groups": [
    {"name": "cert-admins"},
    {"name": "cert-viewers"},
    {"name": "platform", "subGroups": [{"name": "cert-approvers"}]}
  ],
  "clients": [
    {
      "clientId": "certrotate",
      "name": "CertRotate",
      "enabled": true,
      "protocol": "openid-connect",
      "publicClient": false,
      "secret": "@CLIENT_SECRET@",
      "standardFlowEnabled": true,
      "implicitFlowEnabled": false,
      "directAccessGrantsEnabled": false,
      "serviceAccountsEnabled": false,
      "redirectUris": ["@CERTROTATE_URL@/api/auth/oidc/callback"],
      "webOrigins": [],
      "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": "+"},
      "defaultClientScopes": ["web-origins", "profile", "email", "roles"],
      "protocolMappers": [
        {
          "name": "groups",
          "protocol": "openid-connect",
          "protocolMapper": "oidc-group-membership-mapper",
          "consentRequired": false,
          "config": {"claim.name": "groups", "full.path": "true", "id.token.claim": "true", "access.token.claim": "true", "userinfo.token.claim": "true"}
        }
      ]
    }
  ],
  "users": [
    {"username": "ayse", "enabled": true, "emailVerified": true, "email": "ayse@corp.test", "firstName": "Ayşe", "lastName": "Yılmaz",
     "credentials": [{"type": "password", "value": "ayse-pass", "temporary": false}], "groups": ["/cert-admins"]},
    {"username": "mehmet", "enabled": true, "emailVerified": true, "email": "mehmet@corp.test", "firstName": "Mehmet", "lastName": "K",
     "credentials": [{"type": "password", "value": "mehmet-pass", "temporary": false}], "groups": ["/cert-viewers"]},
    {"username": "can", "enabled": true, "emailVerified": true, "email": "can@corp.test", "firstName": "Can", "lastName": "A",
     "credentials": [{"type": "password", "value": "can-pass", "temporary": false}], "groups": ["/platform/cert-approvers"]},
    {"username": "nobody", "enabled": true, "emailVerified": true, "email": "nobody@corp.test", "firstName": "No", "lastName": "Group",
     "credentials": [{"type": "password", "value": "nobody-pass", "temporary": false}], "groups": []}
  ]
}
