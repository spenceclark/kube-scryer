variable "cluster_name" {
  type    = string
  default = "scryer-demo"
}

# Turn off to test KubeScryer's "metrics unavailable" path, or if DOKS already serves
# v1beta1.metrics.k8s.io itself.
variable "enable_metrics_server" {
  type    = bool
  default = true
}

# Prometheus, for usage over time. Off leaves KubeScryer with current usage only.
variable "enable_prometheus" {
  type    = bool
  default = true
}

# Where `demo up` and KubeScryer find the identities. Gitignored (*.kubeconfig).
variable "readonly_kubeconfig_path" {
  type    = string
  default = "../scryer-readonly.kubeconfig"
}

variable "scoped_kubeconfig_path" {
  type    = string
  default = "../scryer-scoped.kubeconfig"
}

variable "admin_kubeconfig_path" {
  type    = string
  default = "../scryer-admin.kubeconfig"
}
