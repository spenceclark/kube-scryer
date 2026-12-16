# One DigitalOcean load balancer for every Ingress; hosts are <name>.<ip>.nip.io, so no DNS.
# wait = true: the workloads stack needs the load balancer IP, and Helm waits for it.
resource "helm_release" "ingress_nginx" {
  name       = "ingress-nginx"
  namespace  = "platform"
  repository = "https://kubernetes.github.io/ingress-nginx"
  chart      = "ingress-nginx"
  version    = "4.15.1"
  wait       = true
  timeout    = 600

  values = [yamlencode({
    controller = {
      ingressClassResource = { name = "nginx", default = true }
      nodeSelector         = { pool = "workers" }
      resources            = { requests = { cpu = "100m", memory = "128Mi" } }
      service = {
        annotations = {
          "service.beta.kubernetes.io/do-loadbalancer-name" = "${var.cluster_name}-ingress"
        }
      }
      admissionWebhooks = { patch = { nodeSelector = { pool = "workers" } } }
    }
  })]

  depends_on = [kubernetes_manifest.namespace]
}

resource "helm_release" "metrics_server" {
  count = var.enable_metrics_server ? 1 : 0

  name       = "metrics-server"
  namespace  = "platform"
  repository = "https://kubernetes-sigs.github.io/metrics-server/"
  chart      = "metrics-server"
  version    = "3.14.0"
  wait       = true

  values = [yamlencode({
    args         = ["--kubelet-preferred-address-types=InternalIP"]
    nodeSelector = { pool = "workers" }
  })]

  depends_on = [kubernetes_manifest.namespace]
}

# History for KubeScryer, which otherwise only sees current usage. Same values file as on kind.
# Brings the monitoring.coreos.com CRDs, so the cluster also has some custom resources.
resource "helm_release" "prometheus" {
  count = var.enable_prometheus ? 1 : 0

  name       = "prometheus"
  namespace  = "platform"
  repository = "https://prometheus-community.github.io/helm-charts"
  chart      = "kube-prometheus-stack"
  version    = "96.3.0"
  wait       = true
  timeout    = 600

  values = [file("${path.module}/../k8s/_helm/prometheus.yaml")]

  depends_on = [kubernetes_manifest.namespace]
}

# A node agent on the workers pool only (no toleration for the batch taint), so its DaemonSet
# count differs from node-probe's. Output goes to stdout: no log backend to pay for.
resource "helm_release" "fluent_bit" {
  name       = "fluent-bit"
  namespace  = "platform"
  repository = "https://fluent.github.io/helm-charts"
  chart      = "fluent-bit"
  version    = "0.59.0"
  wait       = false

  values = [yamlencode({
    nodeSelector = { pool = "workers" }
    resources = {
      requests = { cpu = "20m", memory = "32Mi" }
      limits   = { memory = "128Mi" }
    }
    config = {
      inputs  = <<-INI
        [INPUT]
            Name tail
            Path /var/log/containers/*.log
            Exclude_Path /var/log/containers/fluent-bit*
            multiline.parser docker, cri
            Tag kube.*
            Mem_Buf_Limit 5MB
            Skip_Long_Lines On
        INI
      outputs = <<-INI
        [OUTPUT]
            Name stdout
            Match kube.*
            Format json_lines
        INI
    }
  })]

  depends_on = [kubernetes_manifest.namespace]
}
