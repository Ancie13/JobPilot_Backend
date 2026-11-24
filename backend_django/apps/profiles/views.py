from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.profiles.models import CandidateProfile
from apps.profiles.serializers import CandidateProfileSerializer


class MyProfileView(APIView):
    permission_classes = [IsAuthenticated]

    def get_profile(self, user):
        profile, _ = CandidateProfile.objects.get_or_create(user=user)
        return profile

    def get(self, request):
        return Response(CandidateProfileSerializer(self.get_profile(request.user)).data)

    def put(self, request):
        return self.save_profile(request)

    def patch(self, request):
        return self.save_profile(request, partial=True)

    def save_profile(self, request, partial=False):
        profile = self.get_profile(request.user)
        serializer = CandidateProfileSerializer(
            profile, data=request.data, partial=partial
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
