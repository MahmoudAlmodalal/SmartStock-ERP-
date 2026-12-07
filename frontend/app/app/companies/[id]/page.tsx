import AuthScreen from "../../../auth-screen";

export default async function CompanyPage({ params }: { params: Promise<{ id: string }> }) {
  return <AuthScreen protectedPage companyId={(await params).id} />;
}
