data "kubernetes_service_v1" "ingress" {
  metadata {
    name      = "ingress-nginx-controller"
    namespace = "platform"
  }
  depends_on = [helm_release.ingress_nginx]
}

output "ingress_ip" {
  value = data.kubernetes_service_v1.ingress.status[0].load_balancer[0].ingress[0].ip
}

output "readonly_kubeconfig" {
  value = abspath(local_sensitive_file.kubeconfig["readonly"].filename)
}

output "scoped_kubeconfig" {
  value = abspath(local_sensitive_file.kubeconfig["scoped"].filename)
}

output "admin_kubeconfig" {
  value = abspath(local_sensitive_file.kubeconfig["admin"].filename)
}
