package test

import (
	"encoding/json"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"multiregiontests/internal/helpers"
	kubectlHelpers "multiregiontests/internal/helpers/kubectl"

	"github.com/gruntwork-io/terratest/modules/k8s"
	"github.com/gruntwork-io/terratest/modules/shell"
	"github.com/stretchr/testify/require"
)

const (
	remoteChartSource = "https://helm.camunda.io"

	resourceDir         = "." // only used for the process deployment file
	terraformDir        = "../terraform/clusters"
	kubeConfigPrimary   = "./kubeconfig-london"
	kubeConfigSecondary = "./kubeconfig-paris"
	k8sManifests        = "../procedure/manifests"
	tenantId            = "test-tenant"

	teleportCluster = "camunda.teleport.sh-camunda-ci-eks"
)

var (
	// No fallback: the workflow sets HELM_CHART_VERSION, keeping one pinned version to maintain.
	remoteChartVersion = helpers.GetEnv("HELM_CHART_VERSION", "")
	// The default targets the public Helm repo (no private registry auth). CI overrides
	// HELM_CHART_NAME to a local, source-built chart directory for the pre-release
	// (dev-latest) line, since that chart is not published to the public repo.
	remoteChartName = helpers.GetEnv("HELM_CHART_NAME", "camunda/camunda-platform")
	globalImageTag  = helpers.GetEnv("GLOBAL_IMAGE_TAG", "")                                                                // allows overwriting the image tag via GHA of every Camunda image
	clusterName     = helpers.GetEnv("CLUSTER_NAME", "nightly")                                                             // allows supplying random cluster name via GHA
	cluster0Name    = helpers.GetEnv("CLUSTER_0_NAME", fmt.Sprintf("%s-london", helpers.GetEnv("CLUSTER_NAME", "nightly"))) // kubectl context name for cluster 0
	cluster1Name    = helpers.GetEnv("CLUSTER_1_NAME", fmt.Sprintf("%s-paris", helpers.GetEnv("CLUSTER_NAME", "nightly")))  // kubectl context name for cluster 1
	backupName      = helpers.GetEnv("BACKUP_NAME", "nightly")                                                              // allows supplying random backup name via GHA
	backupBucket    = helpers.GetEnv("BACKUP_BUCKET", fmt.Sprintf("%s-elastic-backup", clusterName))                        // allows supplying backup bucket name via GHA
	awsProfile      = helpers.GetEnv("AWS_PROFILE", "infraex")

	primary   helpers.Cluster
	secondary helpers.Cluster

	// Allows setting namespaces via GHA
	primaryNamespace   = helpers.GetEnv("CAMUNDA_NAMESPACE_0", "c8-snap-cluster-0")
	secondaryNamespace = helpers.GetEnv("CAMUNDA_NAMESPACE_1", "c8-snap-cluster-1")

	baseHelmVars = map[string]string{}
	timeout      = "600s"
	retries      = 20

	// Manifest management
	defaultValuesYaml      = helpers.GetEnv("DEFAULT_VALUES_YAML", "../helm-values/camunda-values.yml")
	eckElasticValuesYaml   = helpers.GetEnv("ECK_ELASTIC_VALUES_YAML", "../../../../generic/kubernetes/operator-based/elasticsearch/camunda-elastic-values.yml")
	eckElasticClusterYaml  = helpers.GetEnv("ECK_ELASTIC_CLUSTER_YAML", "../../../../generic/kubernetes/operator-based/elasticsearch/elasticsearch-cluster-dual-region.yml")
	region0ValuesYaml      = helpers.GetEnv("REGION0_VALUES_YAML", "../helm-values/region0/camunda-values.yml")
	region1ValuesYaml      = helpers.GetEnv("REGION1_VALUES_YAML", "../helm-values/region1/camunda-values.yml")
	multiTenancyValuesYaml = helpers.GetEnv("MULTI_TENANCY_VALUES_YAML", "./fixtures/multi-tenancy.yml")
	extraValuesYaml        = helpers.GetEnv("EXTRA_VALUES_YAML", "")
)

// AWS EKS Multi-Region Tests

func TestAWSDeployDualRegCamunda(t *testing.T) {
	t.Log("[2 REGION TEST] Deploy Camunda 8 in multi region mode 🚀")

	if globalImageTag != "" {
		t.Log("[GLOBAL IMAGE TAG] Overwriting image tag for all Camunda images with " + globalImageTag)
		// global.image.tag does not overwrite the image tag for all images
		baseHelmVars = helpers.OverwriteImageTag(baseHelmVars, globalImageTag)
	}

	// Runs the tests sequentially
	for _, testFuncs := range []struct {
		name  string
		tfunc func(*testing.T)
	}{
		// Camunda 8 Deployment
		{"TestInitKubernetesHelpers", initKubernetesHelpers},
		{"TestDeployC8Helm", func(t *testing.T) { deployC8Helm(t, []string{defaultValuesYaml}) }},
		{"TestCheckC8RunningProperly", checkC8RunningProperly},
		{"TestDeployC8processAndCheck", func(t *testing.T) { deployC8processAndCheck(t, 6, "default", "") }},
		{"TestCheckElasticsearchClusterHealth", checkElasticsearchClusterHealth},
		{"TestCheckTheMath", checkTheMath},
	} {
		t.Run(testFuncs.name, testFuncs.tfunc)
	}
}

// Simplified failover procedure for 8.6+
func TestAWSDualRegFailover_8_6_plus(t *testing.T) {
	t.Log("[2 REGION TEST] Checking Failover procedure for 8.6+ 🚀")

	if globalImageTag != "" {
		t.Log("[GLOBAL IMAGE TAG] Overwriting image tag for all Camunda images with " + globalImageTag)
		// global.image.tag does not overwrite the image tag for all images
		baseHelmVars = helpers.OverwriteImageTag(baseHelmVars, globalImageTag)
	}

	// Runs the tests sequentially
	for _, testFuncs := range []struct {
		name  string
		tfunc func(*testing.T)
	}{
		// Multi-Region Operational Procedure
		// Failover
		{"TestInitKubernetesHelpers", initKubernetesHelpers},
		{"TestDeleteSecondaryRegion", deleteSecondaryRegion},
		{"TestRemoveSecondaryBrokers", removeSecondaryBrokers},
		{"TestDisableElasticExportersToSecondary", disableElasticExportersToSecondary},
		{"TestCheckTheMathFailover", checkTheMathFailover_8_6_plus},
		{"TestDeployC8processAndCheck", func(t *testing.T) { deployC8processAndCheck(t, 12, "failover", "") }},
	} {
		t.Run(testFuncs.name, testFuncs.tfunc)
	}
}

// Simplified failback procedure for 8.6+
func TestAWSDualRegFailback_8_6_plus(t *testing.T) {
	t.Log("[2 REGION TEST] Running tests for AWS EKS Multi-Region 🚀")

	if globalImageTag != "" {
		t.Log("[GLOBAL IMAGE TAG] Overwriting image tag for all Camunda images with " + globalImageTag)
		// global.image.tag does not overwrite the image tag for all images
		baseHelmVars = helpers.OverwriteImageTag(baseHelmVars, globalImageTag)
	}

	// Runs the tests sequentially
	for _, testFuncs := range []struct {
		name  string
		tfunc func(*testing.T)
	}{
		// Multi-Region Operational Procedure
		// Failback
		{"TestInitKubernetesHelpers", initKubernetesHelpers},
		{"TestDeployElasticsearchCRSecondary", func(t *testing.T) { deployElasticsearchCR(t, secondary) }},
		{"TestWaitForElasticsearchReady", func(t *testing.T) { waitForElasticsearchReady(t, secondary) }},
		{"TestSyncElasticsearchPasswords", syncElasticsearchPasswords},
		{"TestRecreateCamundaInSecondary", func(t *testing.T) { redeployWithoutOperateTasklist(t, secondary, true) }},
		{"TestRedeployCamundaInPrimary", func(t *testing.T) { redeployWithoutOperateTasklist(t, primary, false) }},
		{"TestCheckC8RunningProperly", checkC8RunningProperly},
		{"TestStopZeebeExporters", stopZeebeExporters},
		{"TestCreateElasticBackupRepoPrimary", createElasticBackupRepoPrimary},
		{"TestCreateElasticBackupPrimary", createElasticBackupPrimary},
		{"TestCheckThatElasticBackupIsPresentPrimary", checkThatElasticBackupIsPresentPrimary},
		{"TestCreateElasticBackupRepoSecondary", createElasticBackupRepoSecondary},
		{"TestCheckThatElasticBackupIsPresentSecondary", checkThatElasticBackupIsPresentSecondary},
		{"TestRestoreElasticBackupSecondary", restoreElasticBackupSecondary},
		{"TestCheckElasticsearchClusterHealthAfterRestore", checkElasticsearchClusterHealth},
		{"TestEnableElasticExportersToSecondary", enableElasticExportersToSecondary},
		{"TestStartZeebeExporters", startZeebeExporters},
		{"TestAddSecondaryBrokers", addSecondaryBrokers},
		{"TestRedeployC8ToEnableOperateTasklist", func(t *testing.T) { deployC8Helm(t, []string{defaultValuesYaml}) }},
		{"TestCheckC8RunningProperly", checkC8RunningProperly},
		{"TestVerifyExporterStatus", func(t *testing.T) { verifyExporterStatus(t) }},
		{"TestDeployC8processAndCheck", func(t *testing.T) { deployC8processAndCheck(t, 18, "default", "") }},
		{"TestCheckElasticsearchProcessInstanceCount", func(t *testing.T) { checkElasticsearchProcessInstanceCount(t) }},
		{"TestCheckElasticsearchClusterHealthAfterProcessDeploy", checkElasticsearchClusterHealth},
		{"TestCheckTheMath", checkTheMath},
	} {
		t.Run(testFuncs.name, testFuncs.tfunc)
	}
}

func TestMultiTenancyDualReg(t *testing.T) {
	t.Log("[2 REGION TEST] Testing Multi-Tenancy in multi region mode 🚀")

	if globalImageTag != "" {
		t.Log("[GLOBAL IMAGE TAG] Overwriting image tag for all Camunda images with " + globalImageTag)
		// global.image.tag does not overwrite the image tag for all images
		baseHelmVars = helpers.OverwriteImageTag(baseHelmVars, globalImageTag)
	}

	// Runs the tests sequentially
	for _, testFuncs := range []struct {
		name  string
		tfunc func(*testing.T)
	}{
		{"TestInitKubernetesHelpers", initKubernetesHelpers},
		{"TestDeployC8Helm", func(t *testing.T) {
			deployC8HelmWithFinalValues(t, []string{defaultValuesYaml}, multiTenancyValuesYaml)
		}},
		{"TestCheckC8RunningProperly", checkC8RunningProperly},
		{"TestDeployC8processAndCheck", func(t *testing.T) { deployC8processAndCheck(t, 24, "default", "<default>") }}, // assumes previous tests to be executed
		{"TestCreateTestTenant", createTestTenant},
		{"TestCheckTenantExists", checkTenantExists},
		{"TestDeployC8processAndCheckWithTenant", func(t *testing.T) { deployC8processAndCheck(t, 6, "default", tenantId) }},
	} {
		t.Run(testFuncs.name, testFuncs.tfunc)
	}
}

func TestDebugStep(t *testing.T) {
	t.Log("[DEBUG] Debugging step 🚀")

	// Runs the tests sequentially
	for _, testFuncs := range []struct {
		name  string
		tfunc func(*testing.T)
	}{
		{"TestInitKubernetesHelpers", initKubernetesHelpers},
		{"TestDebugStep", debugStep},
	} {
		t.Run(testFuncs.name, testFuncs.tfunc)
	}
}

func TestAWSDualRegCleanup(t *testing.T) {
	t.Log("[2 REGION TEST] Cleaning up the environment 🚀")

	// Runs the tests sequentially
	for _, testFuncs := range []struct {
		name  string
		tfunc func(*testing.T)
	}{
		{"TestInitKubernetesHelpers", initKubernetesHelpers},
		{"TestTeardownAllC8Helm", teardownAllC8Helm},
	} {
		t.Run(testFuncs.name, testFuncs.tfunc)
	}
}

// Single Test functions

func initKubernetesHelpers(t *testing.T) {

	if helpers.IsTeleportEnabled() {
		// Teleport-proxied clusters are slower on every wait, so widen the budgets
		// once, here, rather than as a side effect of whichever deploy step happens
		// to run first: a suite such as the failback one reaches its waits before
		// any deploy step, and used to run them on the non-Teleport budget.
		timeout = "1800s"
		retries = 100

		t.Log("[K8S INIT] Initializing Kubernetes helpers with Teleport 🚀")
		primary = helpers.Cluster{
			Region:           "eu-west-2",
			ClusterName:      teleportCluster,
			KubectlNamespace: *k8s.NewKubectlOptions("", "kubeconfig", primaryNamespace),
		}
		secondary = helpers.Cluster{
			Region:           "eu-west-3",
			ClusterName:      teleportCluster,
			KubectlNamespace: *k8s.NewKubectlOptions("", "kubeconfig", secondaryNamespace),
		}
	} else {
		t.Log("[K8S INIT] Initializing Kubernetes helpers 🚀")
		primary = helpers.Cluster{
			Region:           "eu-west-2",
			ClusterName:      cluster0Name,
			KubectlNamespace: *k8s.NewKubectlOptions("", kubeConfigPrimary, primaryNamespace),
			KubectlSystem:    *k8s.NewKubectlOptions("", kubeConfigPrimary, "kube-system"),
		}
		secondary = helpers.Cluster{
			Region:           "eu-west-3",
			ClusterName:      cluster1Name,
			KubectlNamespace: *k8s.NewKubectlOptions("", kubeConfigSecondary, secondaryNamespace),
			KubectlSystem:    *k8s.NewKubectlOptions("", kubeConfigSecondary, "kube-system"),
		}
	}
}

func deployC8Helm(t *testing.T, valuesYamlFiles []string) {
	deployC8HelmWithFinalValues(t, valuesYamlFiles, "")
}

func deployC8HelmWithFinalValues(t *testing.T, valuesYamlFiles []string, finalValuesYaml string) {
	t.Log("[C8 HELM] Deploying Camunda Platform Helm Chart 🚀")
	require.NoError(t, validatePartitioningChart(remoteChartName))

	setStringValues := map[string]string{}

	// avoid pod anti-affinity limitations
	baseHelmVars["orchestration.affinity.podAntiAffinity"] = "null"

	// Merge ECK Elasticsearch operator overlay values
	valuesYamlFiles = append(valuesYamlFiles, eckElasticValuesYaml)

	if extraValuesYaml != "" {
		extraValuesYamls := strings.Split(extraValuesYaml, ",")
		valuesYamlFiles = append(valuesYamlFiles, extraValuesYamls...)
	}

	// We have to install both at the same time as otherwise zeebe will not become ready
	kubectlHelpers.InstallUpgradeC8Helm(t, &primary.KubectlNamespace, remoteChartVersion, remoteChartName, remoteChartSource, primaryNamespace, secondaryNamespace, helmValuesFiles(valuesYamlFiles, region0ValuesYaml, finalValuesYaml), 0, baseHelmVars, setStringValues)

	kubectlHelpers.InstallUpgradeC8Helm(t, &secondary.KubectlNamespace, remoteChartVersion, remoteChartName, remoteChartSource, primaryNamespace, secondaryNamespace, helmValuesFiles(valuesYamlFiles, region1ValuesYaml, finalValuesYaml), 1, baseHelmVars, setStringValues)

	// Check that all deployments and Statefulsets are available
	// Terratest has no direct function for Statefulsets, therefore defaulting to pods directly

	k8s.RunKubectl(t, &primary.KubectlNamespace, "get", "pods")
	k8s.RunKubectl(t, &secondary.KubectlNamespace, "get", "pods")

	// Wait for ECK-managed Elasticsearch to be ready in both regions
	k8s.RunKubectl(t, &primary.KubectlNamespace, "wait", "--for=jsonpath={.status.phase}=Ready", "--timeout="+timeout, "elasticsearch/elasticsearch")
	k8s.RunKubectl(t, &primary.KubectlNamespace, "rollout", "status", "--watch", "--timeout="+timeout, "statefulset/camunda-zeebe")

	k8s.RunKubectl(t, &secondary.KubectlNamespace, "wait", "--for=jsonpath={.status.phase}=Ready", "--timeout="+timeout, "elasticsearch/elasticsearch")
	k8s.RunKubectl(t, &secondary.KubectlNamespace, "rollout", "status", "--watch", "--timeout="+timeout, "statefulset/camunda-zeebe")

	// Wait for the gateway to be able to authenticate (CamundaExporter must finish creating ES indices)
	kubectlHelpers.WaitForGatewayAuthReady(t, &primary.KubectlNamespace, 30, 10*time.Second)
	kubectlHelpers.WaitForGatewayAuthReady(t, &secondary.KubectlNamespace, 30, 10*time.Second)

	// connectors last as they depend on the Orchestration Cluster
	waitForConnectorsAvailable(t)
}

func helmValuesFiles(valuesYamlFiles []string, regionValuesYaml, finalValuesYaml string) []string {
	valuesYamlFiles = append(valuesYamlFiles, regionValuesYaml)
	if finalValuesYaml != "" {
		valuesYamlFiles = append(valuesYamlFiles, finalValuesYaml)
	}
	return valuesYamlFiles
}

// waitForConnectorsAvailable waits for the connectors deployment of both regions.
// Each region runs its own, so both have to become available: a secondary region
// whose connectors never start would otherwise only surface much later, as a
// connector flow that silently never runs there.
func waitForConnectorsAvailable(t *testing.T) {
	for _, kubectlOptions := range []*k8s.KubectlOptions{&primary.KubectlNamespace, &secondary.KubectlNamespace} {
		err := k8s.WaitUntilDeploymentAvailableE(t, kubectlOptions, "camunda-connectors", retries, 20*time.Second)
		if err != nil {
			t.Logf("[C8 HELM] camunda-connectors deployment not available in %s, dumping container logs...", kubectlOptions.Namespace)
			output, _ := k8s.RunKubectlAndGetOutputE(t, kubectlOptions, "logs", "-l", "app.kubernetes.io/component=connectors", "--tail=200", "--all-containers=true")
			t.Logf("[C8 HELM] camunda-connectors logs:\n%s", output)
			t.Fatalf("[C8 HELM] camunda-connectors deployment failed to become available in %s: %v", kubectlOptions.Namespace, err)
		}
	}
}

func checkC8RunningProperly(t *testing.T) {
	t.Log("[C8 CHECK] Checking if Camunda Platform is running properly 🚦")
	kubectlHelpers.CheckC8RunningProperly(t, primary, primaryNamespace, secondaryNamespace)
}

func deployC8processAndCheck(t *testing.T, expectedProcesses int, mode, tenantId string) {
	t.Log("[C8 PROCESS] Deploying a process and checking if it's running 🚀")

	tmpExpectedProcesses := expectedProcesses

	kubectlHelpers.DeployC8processAndCheck(t, primary, resourceDir, tenantId)

	kubectlHelpers.CheckOperateForProcesses(t, primary, tenantId)

	if mode != "failover" {
		kubectlHelpers.CheckOperateForProcesses(t, secondary, tenantId)
	}

	kubectlHelpers.CheckOperateForProcessInstances(t, primary, tmpExpectedProcesses, tenantId)

	if mode != "failover" {
		kubectlHelpers.CheckOperateForProcessInstances(t, secondary, tmpExpectedProcesses, tenantId)
	}
}

func createTestTenant(t *testing.T) {
	t.Log("[TENANT] Creating test tenant 🏢")

	name := "Test Tenant"
	description := "A test tenant for multi-region testing"

	// Create tenant in primary cluster
	kubectlHelpers.CreateTenant(t, primary, tenantId, name, description)

	// Assign admin role to the tenant
	t.Log("[TENANT] Assigning admin role to tenant")
	kubectlHelpers.AssignRoleToTenant(t, primary, tenantId, "admin")

	// Wait a moment for tenant to be propagated
	t.Log("[TENANT] Waiting for tenant to be propagated...")
	time.Sleep(5 * time.Second)
}

func checkTenantExists(t *testing.T) {
	t.Log("[TENANT] Checking if tenant exists 🔍")

	// Check tenant exists in primary cluster
	kubectlHelpers.CheckTenantExists(t, primary, tenantId)

	// Check tenant exists in secondary cluster
	kubectlHelpers.CheckTenantExists(t, secondary, tenantId)
}

func teardownAllC8Helm(t *testing.T) {
	t.Log("[C8 HELM TEARDOWN] Tearing down Camunda Platform Helm Chart 🚀")
	kubectlHelpers.TeardownC8Helm(t, &primary.KubectlNamespace)
	kubectlHelpers.TeardownC8Helm(t, &secondary.KubectlNamespace)
}

func debugStep(t *testing.T) {
	t.Log("[DEBUG] Debugging step 🚀")

	t.Log("[DEBUG] Running kubectl get pods")

	k8s.RunKubectl(t, &primary.KubectlNamespace, "get", "pods")
	k8s.RunKubectl(t, &secondary.KubectlNamespace, "get", "pods")

	t.Log("[DEBUG] Running kubectl describe pods")

	k8s.RunKubectl(t, &primary.KubectlNamespace, "describe", "pods")
	k8s.RunKubectl(t, &secondary.KubectlNamespace, "describe", "pods")

	t.Log("[DEBUG] Running kubectl describe configmaps")

	k8s.RunKubectl(t, &primary.KubectlNamespace, "describe", "configmaps")
	k8s.RunKubectl(t, &secondary.KubectlNamespace, "describe", "configmaps")

	kubectlHelpers.DumpAllPodLogs(t, &primary.KubectlNamespace)
	kubectlHelpers.DumpAllPodLogs(t, &secondary.KubectlNamespace)
}

// Multi-Region Operational Procedure Additions

// ElasticSearch

func createElasticBackupRepoPrimary(t *testing.T) {
	t.Log("[ELASTICSEARCH] Creating Elasticsearch Backup Repository 🚀")

	kubectlHelpers.ConfigureElasticBackup(t, primary, backupBucket, remoteChartVersion)
}

func createElasticBackupPrimary(t *testing.T) {
	t.Log("[ELASTICSEARCH BACKUP] Creating Elasticsearch Backup 🚀")

	kubectlHelpers.CreateElasticBackup(t, primary, backupName)
}

func checkThatElasticBackupIsPresentPrimary(t *testing.T) {
	t.Log("[ELASTICSEARCH BACKUP] Checking if Elasticsearch Backup is present 🚀")

	kubectlHelpers.CheckThatElasticBackupIsPresent(t, primary, backupName, backupBucket, remoteChartVersion)
}

func createElasticBackupRepoSecondary(t *testing.T) {
	t.Log("[ELASTICSEARCH] Creating Elasticsearch Backup Repository 🚀")

	kubectlHelpers.ConfigureElasticBackup(t, secondary, backupBucket, remoteChartVersion)
}

func checkThatElasticBackupIsPresentSecondary(t *testing.T) {
	t.Log("[ELASTICSEARCH BACKUP] Checking if Elasticsearch Backup is present 🚀")

	kubectlHelpers.CheckThatElasticBackupIsPresent(t, secondary, backupName, backupBucket, remoteChartVersion)
}

func restoreElasticBackupSecondary(t *testing.T) {
	t.Log("[ELASTICSEARCH BACKUP] Restoring Elasticsearch Backup 🚀")

	kubectlHelpers.RestoreElasticBackup(t, secondary, backupName)
}

func checkElasticsearchClusterHealth(t *testing.T) {
	t.Log("[ELASTICSEARCH HEALTH] Checking cluster health in both regions 🚀")

	kubectlHelpers.CheckElasticsearchClusterHealth(t, primary)
	kubectlHelpers.CheckElasticsearchClusterHealth(t, secondary)
}

func verifyExporterStatus(t *testing.T) {
	t.Log("[EXPORTER STATUS] Verifying exporter status after failback 🔍")
	kubectlHelpers.VerifyExporterStatus(t, primary)
}

func checkElasticsearchProcessInstanceCount(t *testing.T) {
	t.Log("[ES DEBUG] Checking ES process instance count in both regions 🔍")
	kubectlHelpers.CheckElasticsearchProcessInstanceCount(t, primary)
	kubectlHelpers.CheckElasticsearchProcessInstanceCount(t, secondary)
}

func deleteSecondaryRegion(t *testing.T) {
	t.Log("[REGION REMOVAL] Deleting secondary region 🚀")

	kubectlHelpers.TeardownC8Helm(t, &secondary.KubectlNamespace)
}

// deployElasticsearchCR re-applies the ECK Elasticsearch custom resource.
// Used during failback after TeardownC8Helm has deleted it.
func deployElasticsearchCR(t *testing.T, cluster helpers.Cluster) {
	t.Logf("[ECK] Deploying Elasticsearch CR in %s 🚀", cluster.ClusterName)

	k8s.KubectlApply(t, &cluster.KubectlNamespace, eckElasticClusterYaml)
}

// waitForElasticsearchReady waits for the ECK-managed Elasticsearch cluster to reach Ready state.
func waitForElasticsearchReady(t *testing.T, cluster helpers.Cluster) {
	t.Logf("[ECK] Waiting for Elasticsearch to be Ready in %s ⏳", cluster.ClusterName)

	k8s.RunKubectl(t, &cluster.KubectlNamespace, "wait", "--for=jsonpath={.status.phase}=Ready", "--timeout="+timeout, "elasticsearch/elasticsearch")
}

// syncElasticsearchPasswords reads ECK-generated passwords from both regions and creates
// cross-region password secrets (elasticsearch-es-password-region-0, elasticsearch-es-password-region-1)
// in both namespaces so that Zeebe exporters can authenticate against the remote region's Elasticsearch.
func syncElasticsearchPasswords(t *testing.T) {
	t.Log("[ES PASSWORDS] Syncing Elasticsearch passwords across regions 🔑")

	if helpers.IsTeleportEnabled() {
		os.Setenv("KUBECONFIG", "./kubeconfig")
		os.Setenv("CLUSTER_0", primary.ClusterName)
		os.Setenv("CLUSTER_1", primary.ClusterName)
	} else {
		os.Setenv("KUBECONFIG", kubeConfigPrimary+":"+kubeConfigSecondary)
		os.Setenv("CLUSTER_0", primary.ClusterName)
		os.Setenv("CLUSTER_1", secondary.ClusterName)
	}
	os.Setenv("CAMUNDA_NAMESPACE_0", primaryNamespace)
	os.Setenv("CAMUNDA_NAMESPACE_1", secondaryNamespace)

	shell.RunCommand(t, shell.Command{
		Command: "bash",
		Args:    []string{"../procedure/sync_elasticsearch_passwords.sh"},
	})
}

// redeployWithoutOperateTasklist redeploys Camunda in the specified cluster with Operate and Tasklist disabled.
// For secondary cluster, it also disables schema creation to prevent conflicts during DB restore.
func redeployWithoutOperateTasklist(t *testing.T, cluster helpers.Cluster, disableSchemaCreation bool) {
	t.Logf("[C8 HELM] Redeploying Camunda Platform Helm Chart in %s 🚀", cluster.ClusterName)
	require.NoError(t, validatePartitioningChart(remoteChartName))

	region := 0

	// assumption: eu-west-2 = 0 and eu-west-3 = 1
	if cluster.Region == "eu-west-3" {
		region = 1
	}

	setValues := map[string]string{}
	setStringValues := map[string]string{}

	if helpers.IsTeleportEnabled() {
		baseHelmVars["orchestration.affinity.podAntiAffinity"] = "null"
	}

	// We have to disable Operate and Tasklist due to better UX + risk of data loss in case of local actions
	setValues["orchestration.profiles.operate"] = "false"
	setValues["orchestration.profiles.tasklist"] = "false"

	// Disable schema creation if requested (needed for secondary during DB restore)
	if disableSchemaCreation {
		setStringValues["orchestration.env[12].name"] = "CAMUNDA_DATABASE_SCHEMAMANAGER_CREATESCHEMA"
		setStringValues["orchestration.env[12].value"] = "false"
	}

	valuesYamlFiles := []string{defaultValuesYaml}

	// Merge ECK Elasticsearch operator overlay values
	valuesYamlFiles = append(valuesYamlFiles, eckElasticValuesYaml)

	if extraValuesYaml != "" {
		extraValuesYamls := strings.Split(extraValuesYaml, ",")
		valuesYamlFiles = append(valuesYamlFiles, extraValuesYamls...)
	}

	if region == 0 {
		valuesYamlFiles = append(valuesYamlFiles, region0ValuesYaml)
	} else {
		valuesYamlFiles = append(valuesYamlFiles, region1ValuesYaml)
	}

	kubectlHelpers.InstallUpgradeC8Helm(t, &cluster.KubectlNamespace, remoteChartVersion, remoteChartName, remoteChartSource, primaryNamespace, secondaryNamespace, valuesYamlFiles, region, helpers.CombineMaps(baseHelmVars, setValues), setStringValues)

	// Wait for ECK-managed Elasticsearch to be ready
	k8s.RunKubectl(t, &cluster.KubectlNamespace, "wait", "--for=jsonpath={.status.phase}=Ready", "--timeout="+timeout, "elasticsearch/elasticsearch")

	// We can't wait for Zeebe to become ready as it's not part of the cluster, therefore out of service 503
	// We are using instead elastic to become ready as the next steps depend on it, additionally as direct next step we check that the brokers have joined in again.
	// We skip this for region 1 since only region 0 is part of the cluster at this point.
	if region == 0 {
		// TODO(camunda/camunda#55038): during failback a redeployed broker can
		// re-hit the upstream startup hang (management port 9600 never opens, the
		// pod stays 0/1 Running and never self-recovers) when the secondary
		// region's clusterset DNS names are recreated. A plain rollout status would
		// just time out, so use a self-healing wait that restarts any broker stuck
		// Running-but-not-Ready, mirroring check-deployment-ready.sh (which does not
		// run in this Go path). Remove once the upstream broker fix lands.
		// The self-heal spaces consecutive deletes by a full stuck timeout (5 min),
		// so healing several hung brokers is sequential: up to maxSelfHealRestarts
		// (6) spaced deletes plus recovery. Leave enough budget for that worst case
		// instead of failing mid-heal.
		overallTimeout := 40 * time.Minute
		if d, err := time.ParseDuration(timeout); err == nil && d > overallTimeout {
			overallTimeout = d
		}
		kubectlHelpers.WaitForZeebeStatefulSetReadyWithSelfHeal(t, &cluster.KubectlNamespace, "camunda-zeebe", overallTimeout, 5*time.Minute, 15*time.Second)

		// The primary StatefulSet being Ready does not guarantee the cross-region
		// cluster has re-formed to the full broker count yet. Wait for the gateway
		// topology to converge (all brokers, evenly split per region, partitions
		// healthy) before the failback proceeds to steps that assume a converged
		// cluster (e.g. CheckC8RunningProperly, stopZeebeExporters).
		kubectlHelpers.WaitForClusterTopologyConverged(t, &cluster.KubectlNamespace, 8, primaryNamespace, secondaryNamespace, 24, 15*time.Second)
	}
}

func stopZeebeExporters(t *testing.T) {
	t.Log("[ZEEBE EXPORTERS] Stopping Zeebe Exporters 🚀")

	var output string
	var err error
	paused := false

	// Partition distribution may take a while and results in a 500 error, and the
	// gateway can be briefly unreachable while brokers restart, so retry on both
	// connection errors and non-2xx responses instead of failing on the first one.
	for i := 0; i < 10; i++ {
		output, err = k8s.RunKubectlAndGetOutputE(t, &primary.KubectlNamespace, "exec", kubectlHelpers.ElasticsearchPodName, "--", "curl", "-i", "--max-time", "15", "camunda-zeebe-gateway:9600/actuator/exporting/pause", "-XPOST")
		if err == nil && strings.Contains(output, "HTTP/1.1 20") {
			t.Log("[ZEEBE EXPORTERS] Output contains a 20x response")
			paused = true
			break
		}
		if err != nil {
			t.Logf("[ZEEBE EXPORTERS] Pause request failed (attempt %d/10), retrying: %v", i+1, err)
		} else {
			t.Log("[ZEEBE EXPORTERS] Pausing exporters failed, retrying...")
		}
		time.Sleep(30 * time.Second)
	}

	// `curl -i` exits 0 even on a 4xx/5xx response, so a nil err alone does not imply
	// success; assert on the actual 20x outcome, surfacing the last err and response.
	require.True(t, paused, "[ZEEBE EXPORTERS] failed to pause exporters within retries (last err: %v, last response: %s)", err, output)
	t.Logf("[ZEEBE EXPORTERS] Paused exporters: %s", output)
}

func startZeebeExporters(t *testing.T) {
	t.Log("[ZEEBE EXPORTERS] Starting Zeebe Exporters 🚀")

	var output string
	var err error
	resumed := false

	// Partition distribution may take a while and results in a 500 error, and the
	// gateway can be briefly unreachable while brokers restart, so retry on both
	// connection errors and non-2xx responses instead of failing on the first one.
	for i := 0; i < 10; i++ {
		output, err = k8s.RunKubectlAndGetOutputE(t, &primary.KubectlNamespace, "exec", kubectlHelpers.ElasticsearchPodName, "--", "curl", "-i", "--max-time", "15", "camunda-zeebe-gateway:9600/actuator/exporting/resume", "-XPOST")
		if err == nil && strings.Contains(output, "HTTP/1.1 20") {
			t.Log("[ZEEBE EXPORTERS] Output contains a 20x response")
			resumed = true
			break
		}
		if err != nil {
			t.Logf("[ZEEBE EXPORTERS] Resume request failed (attempt %d/10), retrying: %v", i+1, err)
		} else {
			t.Log("[ZEEBE EXPORTERS] Resuming exporters failed, retrying...")
		}
		time.Sleep(30 * time.Second)
	}

	// `curl -i` exits 0 even on a 4xx/5xx response, so a nil err alone does not imply
	// success; assert on the actual 20x outcome, surfacing the last err and response.
	require.True(t, resumed, "[ZEEBE EXPORTERS] failed to resume exporters within retries (last err: %v, last response: %s)", err, output)
	t.Logf("[ZEEBE EXPORTERS] Resumed exporters: %s", output)
}

func checkTheMath(t *testing.T) {
	t.Log("[MATH] Checking the math 🚀")

	t.Log("[MATH] Checking if the primary deployment has even broker IDs")
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-0")))
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-1")))
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-2")))
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-3")))

	t.Log("[MATH] Checking if the secondary deployment has odd broker IDs")
	require.True(t, helpers.IsOdd(kubectlHelpers.GetZeebeBrokerId(t, &secondary.KubectlNamespace, "camunda-zeebe-0")))
	require.True(t, helpers.IsOdd(kubectlHelpers.GetZeebeBrokerId(t, &secondary.KubectlNamespace, "camunda-zeebe-1")))
	require.True(t, helpers.IsOdd(kubectlHelpers.GetZeebeBrokerId(t, &secondary.KubectlNamespace, "camunda-zeebe-2")))
	require.True(t, helpers.IsOdd(kubectlHelpers.GetZeebeBrokerId(t, &secondary.KubectlNamespace, "camunda-zeebe-3")))
}

func checkTheMathFailover_8_6_plus(t *testing.T) {
	t.Log("[MATH] Checking the math for Failover 🚀")

	t.Log("[MATH] Checking if the primary deployment has even broker IDs")
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-0")))
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-1")))
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-2")))
	require.True(t, helpers.IsEven(kubectlHelpers.GetZeebeBrokerId(t, &primary.KubectlNamespace, "camunda-zeebe-3")))
}

func removeSecondaryBrokers(t *testing.T) {
	t.Log("[FAILOVER] Removing secondary brokers 🚀")

	// Redistribute to remaining brokers. Each request uses its own short-lived
	// port-forward (see GatewayManagementRequest) so a broker restarting during
	// redistribution cannot break a long-lived tunnel.
	status, body, err := kubectlHelpers.GatewayManagementMutate(t, &primary.KubectlNamespace, "PATCH", "/actuator/cluster?force=true", []byte(`{"brokers":{"remove":[1,3,5,7]}}`), 8, 15*time.Second)
	require.NoError(t, err, "[FAILOVER] failed to request broker removal")
	require.Equal(t, 202, status)
	require.NotEmpty(t, body)
	require.Contains(t, body, "plannedChanges")
	require.Contains(t, body, "PARTITION_FORCE_RECONFIGURE")

	t.Log("[FAILOVER] Give the system some time to redistribute the partitions")
	time.Sleep(5 * time.Second)

	// Check that the removal of obsolete brokers was completed, tolerating transient
	// connection drops while brokers restart and self-healing any broker that hangs
	// on the clusterset-DNS race (camunda/camunda#55038) so the change can finish.
	// The self-heal spaces consecutive deletes by a full 90s stuck timeout, so four
	// brokers hung together need ~24 polls just for their deletes, plus recovery:
	// that does not fit the old 20-poll budget, hence 40 polls.
	var lastBody string
	completed := false
	notReadySince := map[string]time.Time{}
	brokerRestarts := 0
	for i := 0; i < 40; i++ {
		status, lastBody, err = kubectlHelpers.GatewayManagementRequest(t, &primary.KubectlNamespace, "GET", "/actuator/cluster", nil)
		if err == nil && status == 200 && !strings.Contains(lastBody, "pendingChange") {
			completed = true
			break
		}
		if err != nil {
			t.Logf("[FAILOVER] cluster status request failed (attempt %d/40), retrying: %v", i+1, err)
		} else {
			t.Log("[FAILOVER] Broker removal not yet completed, retrying...")
		}
		if kubectlHelpers.SelfHealStuckBrokers(t, &secondary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6) == 0 {
			kubectlHelpers.SelfHealStuckBrokers(t, &primary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6)
		}
		time.Sleep(15 * time.Second)
	}

	require.True(t, completed, "[FAILOVER] broker removal did not complete within the retry budget")
	require.Contains(t, lastBody, "COMPLETED")
	require.NotContains(t, lastBody, "pendingChange")
	require.NotContains(t, lastBody, "PARTITION_FORCE_RECONFIGURE")
}

// exporterStatusIs reports whether every entry GET /actuator/exporters lists for
// the given exporter carries the given status.
//
// Parsed, not substring-matched: the engine added a `physicalTenant` field to
// each entry, which a byte-exact `{"exporterId":"x","status":"y"}` comparison
// cannot survive. Each tenant contributes its own entry, so one tenant still
// exporting means the exporter is not disabled cluster-wide. A body that does
// not parse, or never names the exporter, is not evidence and reads false.
func exporterStatusIs(body, exporterID, status string) bool {
	var entries []struct {
		ExporterID string `json:"exporterId"`
		Status     string `json:"status"`
	}
	if err := json.Unmarshal([]byte(body), &entries); err != nil {
		return false
	}

	found := false
	for _, e := range entries {
		if e.ExporterID != exporterID {
			continue
		}
		if e.Status != status {
			return false
		}
		found = true
	}
	return found
}

func disableElasticExportersToSecondary(t *testing.T) {
	t.Log("[FAILOVER] Disabling Elasticsearch Exporters to secondary 🚀")

	status, body, err := kubectlHelpers.GatewayManagementMutate(t, &primary.KubectlNamespace, "POST", "/actuator/exporters/camundaregion1/disable", nil, 8, 15*time.Second)
	require.NoError(t, err, "[FAILOVER] failed to request exporter disable")
	require.Equal(t, 202, status)
	require.NotEmpty(t, body)
	require.Contains(t, body, "DISABLED")
	require.Contains(t, body, "PARTITION_DISABLE_EXPORTER")

	// Check that the exporter was disabled, tolerating transient connection drops and
	// self-healing any broker that hangs on the clusterset-DNS race
	// (camunda/camunda#55038) so the exporter change can finish.
	// The self-heal spaces consecutive deletes by a full 90s stuck timeout, so four
	// brokers hung together need ~24 polls just for their deletes, plus recovery:
	// that does not fit the old 20-poll budget, hence 40 polls.
	var lastBody string
	disabled := false
	notReadySince := map[string]time.Time{}
	brokerRestarts := 0
	for i := 0; i < 40; i++ {
		status, lastBody, err = kubectlHelpers.GatewayManagementRequest(t, &primary.KubectlNamespace, "GET", "/actuator/exporters", nil)
		if err == nil && status == 200 && exporterStatusIs(lastBody, "camundaregion1", "DISABLED") {
			disabled = true
			break
		}
		if err != nil {
			t.Logf("[FAILOVER] exporters status request failed (attempt %d/40), retrying: %v", i+1, err)
		} else {
			t.Log("[FAILOVER] Exporter not yet disabled, retrying...")
		}
		if kubectlHelpers.SelfHealStuckBrokers(t, &secondary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6) == 0 {
			kubectlHelpers.SelfHealStuckBrokers(t, &primary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6)
		}
		time.Sleep(15 * time.Second)
	}

	require.True(t, disabled, "[FAILOVER] exporter was not disabled within the retry budget, last response: %s", lastBody)
	require.True(t, exporterStatusIs(lastBody, "camundaregion0", "ENABLED"), "expected camundaregion0 to be ENABLED, got: %s", lastBody)
	require.True(t, exporterStatusIs(lastBody, "camundaregion1", "DISABLED"), "expected camundaregion1 to be DISABLED, got: %s", lastBody)
}

func enableElasticExportersToSecondary(t *testing.T) {
	t.Log("[FAILBACK] Enabling Elasticsearch Exporters to secondary 🚀")

	status, body, err := kubectlHelpers.GatewayManagementMutate(t, &primary.KubectlNamespace, "POST", "/actuator/exporters/camundaregion1/enable", []byte(`{"initializeFrom":"camundaregion0"}`), 8, 15*time.Second)
	require.NoError(t, err, "[FAILBACK] failed to request exporter enable")
	require.Equal(t, 202, status)
	require.NotEmpty(t, body)
	require.Contains(t, body, "ENABLED")
	require.Contains(t, body, "PARTITION_ENABLE_EXPORTER")

	// Check that the exporter was enabled. It can take a while, and brokers may
	// restart, so tolerate transient connection drops and self-heal any broker that
	// hangs on the clusterset-DNS race (camunda/camunda#55038).
	var lastBody string
	enabled := false
	notReadySince := map[string]time.Time{}
	brokerRestarts := 0
	for i := 0; i < 60; i++ {
		status, lastBody, err = kubectlHelpers.GatewayManagementRequest(t, &primary.KubectlNamespace, "GET", "/actuator/exporters", nil)
		if err == nil && status == 200 && exporterStatusIs(lastBody, "camundaregion1", "ENABLED") {
			enabled = true
			break
		}
		if err != nil {
			t.Logf("[FAILBACK] exporters status request failed (attempt %d/60), retrying: %v", i+1, err)
		} else {
			t.Log("[FAILBACK] Exporter not yet enabled, retrying...")
		}
		if kubectlHelpers.SelfHealStuckBrokers(t, &secondary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6) == 0 {
			kubectlHelpers.SelfHealStuckBrokers(t, &primary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6)
		}
		time.Sleep(15 * time.Second)
	}

	require.True(t, enabled, "[FAILBACK] exporter was not enabled within the retry budget, last response: %s", lastBody)
	require.True(t, exporterStatusIs(lastBody, "camundaregion0", "ENABLED"), "expected camundaregion0 to be ENABLED, got: %s", lastBody)
	require.True(t, exporterStatusIs(lastBody, "camundaregion1", "ENABLED"), "expected camundaregion1 to be ENABLED, got: %s", lastBody)
}

// topologyHasActiveEntry reports whether a cluster response contains any object
// carrying the given numeric id and state.
//
// Walked over the decoded response rather than matched as a substring: the
// engine inserts `physicalTenant` between `id` and `state`, so a literal
// `"id":8,"state":"ACTIVE"` no longer appears even when the entry is present and
// active. A body that does not parse reads false rather than passing on a
// response nobody looked at.
func topologyHasActiveEntry(body string, id int, state string) bool {
	var doc any
	if err := json.Unmarshal([]byte(body), &doc); err != nil {
		return false
	}

	var walk func(any) bool
	walk = func(node any) bool {
		switch v := node.(type) {
		case map[string]any:
			if n, ok := v["id"].(float64); ok && int(n) == id {
				if s, ok := v["state"].(string); ok && s == state {
					return true
				}
			}
			for _, child := range v {
				if walk(child) {
					return true
				}
			}
		case []any:
			for _, child := range v {
				if walk(child) {
					return true
				}
			}
		}
		return false
	}
	return walk(doc)
}

func addSecondaryBrokers(t *testing.T) {
	t.Log("[FAILBACK] Adding secondary brokers 🚀")

	// Request the scaling change and poll for completion. Each request uses its
	// own short-lived port-forward (see GatewayManagementRequest), because a broker
	// pod restarting during partition redistribution tears down a long-lived tunnel
	// and previously failed this step with an EOF on the status poll.
	status, body, err := kubectlHelpers.GatewayManagementMutate(t, &primary.KubectlNamespace, "PATCH", "/actuator/cluster", []byte(`{"brokers":{"add":[1,3,5,7]},"partitions":{"replicationFactor":4}}`), 8, 15*time.Second)
	require.NoError(t, err, "[FAILBACK] failed to request broker addition")
	require.Equal(t, 202, status)
	require.NotEmpty(t, body)
	require.True(t, topologyHasActiveEntry(body, 8, "ACTIVE"), "expected partition 8 to be ACTIVE in the accepted topology, got: %s", body)

	// Check that the addition of new brokers was completed. This can take a while,
	// and brokers restart during redistribution, so tolerate transient connection
	// drops and retry instead of failing on the first dropped request. A broker can
	// also hang on the cross-region clusterset-DNS race while restarting
	// (camunda/camunda#55038), which stalls the partition redistribution forever; so
	// self-heal any broker left Running-but-not-Ready on either region so the
	// StatefulSet recreates it through the DNS-gate init container and the scaling
	// can finish.
	var lastBody string
	completed := false
	notReadySince := map[string]time.Time{}
	brokerRestarts := 0
	for i := 0; i < 60; i++ {
		status, lastBody, err = kubectlHelpers.GatewayManagementRequest(t, &primary.KubectlNamespace, "GET", "/actuator/cluster", nil)
		if err == nil && status == 200 && !strings.Contains(lastBody, "pendingChange") {
			completed = true
			break
		}
		if err != nil {
			t.Logf("[FAILBACK] cluster status request failed (attempt %d/60), retrying: %v", i+1, err)
		} else {
			t.Log("[FAILBACK] Broker addition not yet completed, retrying...")
		}
		if kubectlHelpers.SelfHealStuckBrokers(t, &secondary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6) == 0 {
			kubectlHelpers.SelfHealStuckBrokers(t, &primary.KubectlNamespace, "camunda-zeebe", notReadySince, &brokerRestarts, 90*time.Second, 6)
		}
		time.Sleep(15 * time.Second)
	}

	require.True(t, completed, "[FAILBACK] broker addition did not complete within the retry budget")
	require.Contains(t, lastBody, "COMPLETED")
	require.NotContains(t, lastBody, "pendingChange")

	// Check that the new brokers have become ready, now that they're integrated in the zeebe cluster again
	k8s.RunKubectl(t, &secondary.KubectlNamespace, "rollout", "status", "--watch", "--timeout=300s", "statefulset/camunda-zeebe")

	waitForConnectorsAvailable(t)
}
