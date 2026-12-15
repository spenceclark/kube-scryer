# kubescryer-readonly: read everything except Secrets, in every namespace except restricted.
# RBAC has no deny rule, so the namespace exclusion is done by binding the read role per
# namespace (RoleBindings) and only cluster-scoped kinds cluster-wide. The consequence: listing
# pods with --all-namespaces is forbidden; KubeScryer lists per namespace.
resource "kubernetes_manifest" "rbac" {
  for_each   = local.cluster_docs["rbac.yaml"]
  manifest   = each.value
  depends_on = [kubernetes_manifest.namespace]
}

# The token Secret is a native resource (not k8s/_cluster/readonly-token.yaml, which is for kind)
# so the apply can wait for the token controller to fill it in.
resource "kubernetes_secret_v1" "readonly_token" {
  metadata {
    name      = "kubescryer-readonly-token"
    namespace = "platform"
    annotations = {
      "kubernetes.io/service-account.name" = "kubescryer-readonly"
    }
  }
  type                           = "kubernetes.io/service-account-token"
  wait_for_service_account_token = true

  depends_on = [kubernetes_manifest.rbac]
}

resource "local_sensitive_file" "readonly_kubeconfig" {
  filename        = var.readonly_kubeconfig_path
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
      name = "kubescryer-readonly"
      user = { token = kubernetes_secret_v1.readonly_token.data["token"] }
    }]
    contexts = [{
      name    = "scryer-demo-readonly"
      context = { cluster = var.cluster_name, user = "kubescryer-readonly", namespace = "shop" }
    }]
    "current-context" = "scryer-demo-readonly"
  })
}
