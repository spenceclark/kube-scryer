# Two read-only identities, neither able to read Secrets, and one with full access
# (k8s/_cluster/rbac.yaml):
#   kubescryer-readonly  read everything cluster-wide, so `get pods -A` works. KubeScryer's default.
#   kubescryer-scoped    read role bound per namespace, never in restricted; for forbidden-namespace
#                        and partial-access tests (RBAC has no deny rule, so this is the only way).
#   kubescryer-admin     cluster-admin, to see how KubeScryer handles more access than it needs.
resource "kubernetes_manifest" "rbac" {
  for_each   = local.cluster_docs["rbac.yaml"]
  manifest   = each.value
  depends_on = [kubernetes_manifest.namespace]
}

locals {
  identities = {
    readonly = { account = "kubescryer-readonly", path = var.readonly_kubeconfig_path }
    scoped   = { account = "kubescryer-scoped", path = var.scoped_kubeconfig_path }
    admin    = { account = "kubescryer-admin", path = var.admin_kubeconfig_path }
  }
}

# The token Secrets are native resources (not k8s/_kind/readonly-token.yaml, which is for kind)
# so the apply can wait for the token controller to fill them in.
resource "kubernetes_secret_v1" "token" {
  for_each = local.identities
  metadata {
    name      = "${each.value.account}-token"
    namespace = "platform"
    annotations = {
      "kubernetes.io/service-account.name" = each.value.account
    }
  }
  type                           = "kubernetes.io/service-account-token"
  wait_for_service_account_token = true

  depends_on = [kubernetes_manifest.rbac]
}

resource "local_sensitive_file" "kubeconfig" {
  for_each        = local.identities
  filename        = each.value.path
  file_permission = "0600"
  content = yamlencode({
    apiVersion = "v1"
    kind       = "Config"
    clusters = [{
      name = var.cluster_name
      cluster = {
        server                       = data.digitalocean_kubernetes_cluster.demo.endpoint
        "certificate-authority-data" = local.kube.cluster_ca_certificate
      }
    }]
    users = [{
      name = each.value.account
      user = { token = kubernetes_secret_v1.token[each.key].data["token"] }
    }]
    contexts = [{
      name = "scryer-demo-${each.key}"
      context = merge(
        { cluster = var.cluster_name, user = each.value.account, namespace = "shop" },
        # Tells KubeScryer where Prometheus is; kubectl ignores it.
        var.enable_prometheus ? {
          extensions = [{
            name      = "kubescryer"
            extension = { prometheus = "platform/prometheus-operated:9090" }
          }]
        } : {}
      )
    }]
    "current-context" = "scryer-demo-${each.key}"
  })
}
